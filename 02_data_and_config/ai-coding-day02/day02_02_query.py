from bgp_models import AiopsRouter, session_factory

def main():
    SessionLocal = session_factory()
    session = SessionLocal()

    routers = session.query(AiopsRouter).order_by(AiopsRouter.name).all()

    for r in routers:
        print(f"==================== {r.name} ====================")
        print(f"管理地址: {r.host}")
        print(f"本地AS:   {r.bgp.local_as}")
        print(f"Router ID: {r.bgp.router_id_value}")
        print()

        print("接口规划")
        print(f"{'Interface':<24}{'Address':<16}{'Mask':<16}{'Description'}")
        intfs = sorted(r.interfaces, key=lambda x: x.name)      #按接口名称排序
        for intf in intfs:
            print(f"{intf.name:<24}{intf.address:<16}{intf.mask:<16}{intf.description}")
        print()

        print("BGP邻居")
        print(f"{'Peer IP':<16}{'Remote AS'}")
        for n in r.bgp.neighbors:                           #routers关联的AiopsBgp对象的neighbors属性，通过relationship()定义的
            print(f"{n.peer_ip:<16}{n.remote_as}")
        print()

        print("宣告前缀")
        print(f"{'Prefix':<16}{'Mask'}")
        for net in r.bgp.networks:
            print(f"{net.prefix:<16}{net.mask}")
        print()

    session.close()

if __name__ == "__main__":
    main()
