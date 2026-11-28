import ipaddress
import logging
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from netmiko import ConnectHandler
from netmiko.exceptions import (
    ConfigInvalidException,
    NetmikoAuthenticationException,
    NetmikoTimeoutException,
    ReadTimeout,
)

sys.path.append(str(Path(__file__).parent.parent / "ai-coding-day02"))
from bgp_models import AiopsRouter, session_factory

logging.getLogger("netmiko").setLevel(logging.CRITICAL)
logging.getLogger("paramiko").setLevel(logging.CRITICAL)

USERNAME = "admin"
PASSWORD = "Cisc0123"
MAX_ATTEMPTS = 8
RETRY_WAIT = 5
WORK_DIR = Path(__file__).parent / "work"

# 登录入口：本实验所有设备挂在同一台终端服务器上，靠端口区分控制台。
# 这里按设备名覆盖「登录地址 + 端口」；未列出的设备直接用库里的 host、端口默认 22。
CONSOLE_ENDPOINTS = {
    "C8Kv1": ("172.19.11.140", 2231),
    "C8Kv2": ("172.19.11.140", 2232),
}

_LOG_LOCK = threading.Lock()


def log(message):
    """带时间戳的进度日志；多线程并发时保证一行一条，不互相穿插。"""
    with _LOG_LOCK:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {message}", flush=True)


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


def login_endpoint(plan):
    """按设备名查登录入口，未定义则用库里的 host + 22 端口直连。"""
    return CONSOLE_ENDPOINTS.get(plan["name"], (plan["host"], 22))


def connect(plan):
    host, port = login_endpoint(plan)
    return ConnectHandler(
        device_type="cisco_ios",
        host=host,
        port=port,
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
    host, port = login_endpoint(plan)
    log(f"{name} -> 登录 {host}:{port} …")
    try:
        conn = connect(plan)
    except (NetmikoTimeoutException, NetmikoAuthenticationException, OSError) as exc:
        log(f"{name} -> 连接失败，跳过")
        return {"name": name, "ok": False, "status": f"连接失败：{exc}"}

    try:
        log(f"{name} -> 已登录，开始下发 {len(plan['commands'])} 条命令 …")
        pushed = conn.send_config_set(
            plan["commands"],
            read_timeout=90,
            error_pattern=r"^% (Invalid input|Incomplete command|Ambiguous command)",
        )
        if config_rejected(pushed):
            log(f"{name} -> 配置被设备拒绝")
            return {
                "name": name,
                "ok": False,
                "status": "配置被拒绝",
                "detail": pushed,
            }
        log(f"{name} -> 命令下发完成，正在写入 startup-config …")
        saved = conn.save_config()
        if config_rejected(saved) or "Error" in saved:
            log(f"{name} -> 配置保存失败")
            return {
                "name": name,
                "ok": False,
                "status": "配置保存失败",
                "detail": saved,
            }
        log(f"{name} -> 配置已下发并保存")
        return {"name": name, "ok": True, "status": "配置已下发并保存"}
    except ConfigInvalidException as exc:
        log(f"{name} -> 配置被设备拒绝，已中止下发")
        return {"name": name, "ok": False, "status": f"配置被拒绝：{exc}"}
    except (NetmikoTimeoutException, ReadTimeout, OSError) as exc:
        log(f"{name} -> 下发中断：{exc.__class__.__name__}")
        return {"name": name, "ok": False, "status": f"下发中断：{exc}"}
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
        log(f"{plan['name']}    · 执行 {cmd} …")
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
    host, port = login_endpoint(plan)
    log(f"{name} -> 登录 {host}:{port} 开始核验 …")
    try:
        conn = connect(plan)
    except (NetmikoTimeoutException, NetmikoAuthenticationException, OSError) as exc:
        log(f"{name} -> 核验登录失败")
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
            log(f"{name} -> 第 {attempt}/{MAX_ATTEMPTS} 轮核验开始")
            records = run_checks(conn, plan)
            ok, failures, summary = judge(plan, records)
            rounds.append(records)
            last = (ok, failures, summary)
            if ok:
                log(f"{name} -> 第 {attempt} 轮核验通过")
                break
            log(f"{name} -> 第 {attempt} 轮未通过：{failures[0]}")
            if attempt == MAX_ATTEMPTS:
                break
            log(f"{name} -> {RETRY_WAIT}s 后重试")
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
    log("加载设备计划（读库 + 渲染模板）…")
    plans = load_plans()
    log(f"计划加载完成：{len(plans)} 台设备 -> {', '.join(p['name'] for p in plans)}")

    log("===== 阶段 1/2：并行下发配置 =====")
    with ThreadPoolExecutor(max_workers=len(plans)) as pool:
        futures = [pool.submit(apply_config, plan) for plan in plans]
        applied = [future.result() for future in futures]
    applied.sort(key=lambda item: item["name"])
    log("下发阶段结束，汇总如下")
    print_apply(applied)

    if not all(item["ok"] for item in applied):
        failed = "、".join(item["name"] for item in applied if not item["ok"])
        print()
        print(f"下发未全部完成，跳过业务核验。失败设备：{failed}")
        sys.exit(1)

    log("===== 阶段 2/2：并行业务核验 =====")
    by_name = {plan["name"]: plan for plan in plans}
    with ThreadPoolExecutor(max_workers=len(plans)) as pool:
        futures = {pool.submit(verify_device, plan): plan for plan in plans}
        verified = {}
        for future in as_completed(futures):
            plan = futures[future]
            verified[plan["name"]] = future.result()
            log(f"{plan['name']} -> 核验结束")

    for name in sorted(verified):
        result = verified[name]
        if result["rounds"]:
            write_verify_file(by_name[name], result)
        print_verify(by_name[name], result)

    passed = sum(1 for item in verified.values() if item["ok"])
    log(f"核验全部完成：{passed}/{len(verified)} 台设备通过")

    if not all(item["ok"] for item in verified.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
