import ipaddress
import logging
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from netmiko import ConnectHandler
from netmiko.exceptions import (
    NetmikoAuthenticationException,
    NetmikoTimeoutException,
    ReadTimeout,
)

sys.path.append(str(Path(__file__).parent.parent / "ai-coding-day02"))
from bgp_models import AiopsRouter, session_factory  # noqa: E402

logging.getLogger("netmiko").setLevel(logging.CRITICAL)
logging.getLogger("paramiko").setLevel(logging.CRITICAL)

USERNAME = "admin"
PASSWORD = "Cisc0123"
MAX_ATTEMPTS = 8
RETRY_WAIT = 5
WORK_DIR = Path(__file__).parent / "work"


def load_plans():
    session = session_factory()()
    routers = session.query(AiopsRouter).order_by(AiopsRouter.name).all()
    template_dir = Path(__file__).parent / "templates"
    env = Environment(
        loader=FileSystemLoader(template_dir),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    tpl_intf = env.get_template("interfaces.j2")
    tpl_bgp = env.get_template("bgp.j2")

    plans = []
    for router in routers:
        rendered = (
            tpl_intf.render(interfaces=router.interfaces).strip()
            + "\n"
            + tpl_bgp.render(bgp=router.bgp).strip()
        )
        commands = [line for line in rendered.splitlines() if line.strip()]
        loopback = next(i for i in router.interfaces if i.name == "Loopback100")
        neighbor = router.bgp.neighbors[0]
        network = router.bgp.networks[0]
        prefix = ipaddress.ip_network(f"{network.prefix}/{network.mask}", strict=False)
        plans.append(
            {
                "name": router.name,
                "host": router.host,
                "local_as": router.bgp.local_as,
                "commands": commands,
                "loopback": loopback.address,
                "advertised": str(prefix),
                "neighbor": {
                    "peer_ip": neighbor.peer_ip,
                    "remote_as": neighbor.remote_as,
                },
            }
        )
    session.close()

    by_as = {plan["local_as"]: plan for plan in plans}
    for plan in plans:
        peer = by_as[plan["neighbor"]["remote_as"]]
        plan["expect_prefix"] = peer["advertised"]
        plan["expect_prefix_ip"] = plan["expect_prefix"].split("/")[0]
    return plans


def connect(host):
    return ConnectHandler(
        device_type="cisco_ios",
        host=host,
        username=USERNAME,
        password=PASSWORD,
        conn_timeout=20,
        auth_timeout=20,
        banner_timeout=20,
        fast_cli=False,
    )


def config_rejected(output):
    markers = (
        "Invalid input",
        "Incomplete command",
        "Ambiguous command",
        "Invalid command",
    )
    return any(marker in output for marker in markers)


def apply_config(plan):
    name = plan["name"]
    try:
        conn = connect(plan["host"])
    except (NetmikoTimeoutException, NetmikoAuthenticationException, OSError) as exc:
        return {"name": name, "ok": False, "status": f"连接失败：{exc}"}

    try:
        pushed = conn.send_config_set(plan["commands"], read_timeout=90)
        if config_rejected(pushed):
            return {
                "name": name,
                "ok": False,
                "status": "配置被拒绝",
                "detail": pushed,
            }
        saved = conn.save_config()
        if config_rejected(saved) or "Error" in saved:
            return {
                "name": name,
                "ok": False,
                "status": "配置保存失败",
                "detail": saved,
            }
        return {"name": name, "ok": True, "status": "配置已下发并保存"}
    except (NetmikoTimeoutException, ReadTimeout, OSError) as exc:
        return {"name": name, "ok": False, "status": f"连接失败：{exc}"}
    finally:
        conn.disconnect()


def run_checks(conn, plan):
    prefix_ip = plan["expect_prefix_ip"]
    commands = [
        "show ip bgp summary",
        f"show ip bgp {prefix_ip}",
        f"show ip route {prefix_ip}",
        f"ping {prefix_ip} source Loopback100 repeat 5",
    ]
    records = []
    for cmd in commands:
        timeout = 45 if cmd.startswith("ping") else 30
        output = conn.send_command(cmd, read_timeout=timeout)
        records.append((cmd, output))
    return records


def parse_neighbor(summary, peer_ip):
    for line in summary.splitlines():
        parts = line.split()
        if parts and parts[0] == peer_ip and len(parts) >= 10:
            return parts[2], parts[-1]
    return None, None


def parse_next_hop(route_text):
    match = re.search(r"^\s*\*\s+(\d+\.\d+\.\d+\.\d+)", route_text, re.M)
    if match:
        return match.group(1)
    match = re.search(r"Last update from (\d+\.\d+\.\d+\.\d+)", route_text)
    if match:
        return match.group(1)
    return None


def judge(plan, records):
    summary, bgp_entry, route_text, ping_text = (item[1] for item in records)
    peer_ip = plan["neighbor"]["peer_ip"]
    remote_as = str(plan["neighbor"]["remote_as"])
    prefix = plan["expect_prefix"]
    prefix_ip = plan["expect_prefix_ip"]
    failures = []

    got_as, pfx_state = parse_neighbor(summary, peer_ip)
    neighbor_ok = got_as == remote_as and pfx_state == "1"
    if not neighbor_ok:
        failures.append(
            f"BGP邻居未建立或前缀数不符"
            f"（期望 {peer_ip} AS{remote_as} Prefixes 1，"
            f"实际 AS={got_as} State/PfxRcd={pfx_state}）"
        )

    bgp_ok = (
        prefix in bgp_entry
        and "Network not in table" not in bgp_entry
        and re.search(r"^\s+\d+\s*$", bgp_entry, re.M) is not None
        and peer_ip in bgp_entry
    )
    if not bgp_ok:
        failures.append(f"未收到对端宣告的 {prefix}")

    known = f'Known via "bgp {plan["local_as"]}"'
    next_hop = parse_next_hop(route_text)
    route_ok = known in route_text and next_hop == peer_ip
    if not route_ok:
        failures.append(
            f"路由未按 BGP 安装或下一跳不符"
            f"（期望 Known via bgp {plan['local_as']}，下一跳 {peer_ip}，"
            f"实际下一跳 {next_hop}）"
        )

    rate_match = re.search(r"\((\d+/\d+)\)", ping_text)
    ping_ok = rate_match is not None and rate_match.group(1) == "5/5" and plan["loopback"] in ping_text
    if not ping_ok:
        failures.append(
            f"Loopback100 ping {prefix_ip} 未达到 5/5"
            f"（实际 {rate_match.group(1) if rate_match else '无成功率'}）"
        )

    summary_row = {
        "peer_ip": peer_ip,
        "remote_as": got_as or str(plan["neighbor"]["remote_as"]),
        "prefixes": pfx_state or "-",
        "prefix": prefix,
        "next_hop": next_hop or "-",
        "ping": "5/5" if ping_ok else (rate_match.group(1) if rate_match else "-"),
    }
    return neighbor_ok and bgp_ok and route_ok and ping_ok, failures, summary_row


def verify_device(plan):
    name = plan["name"]
    try:
        conn = connect(plan["host"])
    except (NetmikoTimeoutException, NetmikoAuthenticationException, OSError) as exc:
        return {
            "name": name,
            "ok": False,
            "error": f"连接失败：{exc}",
            "rounds": [],
            "summary": None,
        }

    rounds = []
    try:
        last = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            records = run_checks(conn, plan)
            ok, failures, summary = judge(plan, records)
            rounds.append(records)
            last = (ok, failures, summary)
            if ok or attempt == MAX_ATTEMPTS:
                break
            time.sleep(RETRY_WAIT)
        ok, failures, summary = last
        return {
            "name": name,
            "ok": ok,
            "error": "；".join(failures),
            "rounds": rounds,
            "summary": summary,
        }
    except (NetmikoTimeoutException, ReadTimeout, OSError) as exc:
        return {
            "name": name,
            "ok": False,
            "error": f"查询失败：{exc}",
            "rounds": rounds,
            "summary": None,
        }
    finally:
        conn.disconnect()


def write_verify_file(plan, result):
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    path = WORK_DIR / f"{plan['name']}-verify.txt"
    lines = [f"{plan['name']} · {plan['host']}", ""]
    rounds = result["rounds"]
    multiple = len(rounds) > 1
    for index, records in enumerate(rounds, start=1):
        if multiple:
            lines.append(f"第{index}次")
            lines.append("")
        for cmd, output in records:
            lines.append(cmd)
            lines.append(output.rstrip("\n"))
            lines.append("")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path


def print_apply(results):
    print("==================== 配置下发 ====================")
    print(f"{'Device':<11}{'Status'}")
    for item in results:
        print(f"{item['name']:<11}{item['status']}")
    for item in results:
        if not item["ok"] and item.get("detail"):
            print()
            print(f"{item['name']} 失败详情：")
            print(item["detail"].rstrip())


def print_verify(plan, result):
    print()
    print(f"==================== {plan['name']} 业务核验 ====================")
    if result["summary"] is None:
        print(f"核验失败：{result['error']}")
        if result["rounds"]:
            rel = f"work/{plan['name']}-verify.txt"
            print()
            print(f"核验原文已保存：{rel}")
        return

    row = result["summary"]
    print("BGP邻居")
    print(f"{'Peer IP':<17}{'Remote AS':<13}{'Prefixes'}")
    print(f"{row['peer_ip']:<17}{row['remote_as']:<13}{row['prefixes']}")
    print()
    print("BGP路由")
    print(f"{'Prefix':<21}{'Protocol':<13}{'Next Hop'}")
    protocol = "BGP" if result["ok"] or row["next_hop"] != "-" else "-"
    print(f"{row['prefix']:<21}{protocol:<13}{row['next_hop']}")
    print()
    print("连通性")
    print(f"{'Source':<17}{'Target':<17}{'Ping'}")
    print(f"{'Loopback100':<17}{plan['expect_prefix_ip']:<17}{row['ping']}")
    print()
    print(f"核验原文已保存：work/{plan['name']}-verify.txt")
    if not result["ok"]:
        print(f"核验失败：{result['error']}")


def main():
    plans = load_plans()
    with ThreadPoolExecutor(max_workers=len(plans)) as pool:
        futures = [pool.submit(apply_config, plan) for plan in plans]
        applied = [future.result() for future in futures]
    applied.sort(key=lambda item: item["name"])
    print_apply(applied)

    if not all(item["ok"] for item in applied):
        failed = "、".join(item["name"] for item in applied if not item["ok"])
        print()
        print(f"下发未全部完成，跳过业务核验。失败设备：{failed}")
        sys.exit(1)

    by_name = {plan["name"]: plan for plan in plans}
    with ThreadPoolExecutor(max_workers=len(plans)) as pool:
        futures = {pool.submit(verify_device, plan): plan for plan in plans}
        verified = {}
        for future in as_completed(futures):
            plan = futures[future]
            verified[plan["name"]] = future.result()

    for name in sorted(verified):
        result = verified[name]
        if result["rounds"]:
            write_verify_file(by_name[name], result)
        print_verify(by_name[name], result)

    if not all(item["ok"] for item in verified.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
