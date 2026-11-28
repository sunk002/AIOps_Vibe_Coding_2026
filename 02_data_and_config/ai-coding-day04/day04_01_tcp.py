from netmiko import ConnectHandler
from ntc_templates.parse import parse_output
import os

device_list = [
    {
        "name": "C8Kv1",
        "conn_info": {
            "device_type": "cisco_ios",
            "ip": "172.19.11.140",
            "port": 2231,
            "username": "admin",
            "password": "Cisc0123",
            "secret": "Cisc0123",
        }
    },
    {
        "name": "C8Kv2",
        "conn_info": {
            "device_type": "cisco_ios",
            "ip": "172.19.11.140",
            "port": 2232,
            "username": "admin",
            "password": "Cisc0123",
            "secret": "Cisc0123",
        }
    }
]

TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "templates")
CMD = "show tcp brief all numeric"


def main():
    for dev in device_list:
        dev_name = dev["name"]
        print(f"\n{'='*20} {dev_name} {'='*20}")
        conn = None
        try:
            conn = ConnectHandler(**dev["conn_info"])
            # netmiko原生API：判断是否在特权模式
            if not conn.check_enable_mode():
                print("检测到用户模式，执行enable")
                conn.enable()

            output = conn.send_command_timing(CMD, read_timeout=20)
        except Exception as e:
            print(f"连接/执行失败：{e}")
            continue
        finally:
            if conn:
                conn.disconnect()

        records = parse_output(
            platform="cisco_ios",
            command=CMD,
            data=output,
            template_dir=TEMPLATE_DIR
        )

        if not records:
            print("解析失败，原始回显：")
            print(output)
            continue

        print("解析来源：自定义模板")
        estab_list = [r for r in records if r["state"] == "ESTAB"]
        print(f"\n已建立的 TCP 连接（{len(estab_list)}条）")
        if estab_list:
            print(f"{'Local Address':<40}{'Port':<7}{'Foreign Address':<40}{'Port':<7}{'State'}")
            for item in estab_list:
                print(f"{item['localaddr']:<40}{item['localport']:<7}{item['foreignaddr']:<40}{item['foreignport']:<7}{item['state']}")
        else:
            print("无已建立 TCP 连接")

        listen_ipv4 = [
            r for r in records
            if r["state"] == "LISTEN"
            and "::" not in r["localaddr"]
            and r["localaddr"] != "*"
        ]
        listen_ipv4.sort(key=lambda x: (int(x["localport"]), x["localaddr"]))
        print(f"\nIPv4 侦听端口（{len(listen_ipv4)}条）")
        if listen_ipv4:
            print(f"{'Local Address':<16}{'Port':<7}{'State'}")
            for item in listen_ipv4:
                print(f"{item['localaddr']:<16}{item['localport']:<7}{item['state']}")
        else:
            print("无 IPv4 侦听端口")


if __name__ == "__main__":
    main()
