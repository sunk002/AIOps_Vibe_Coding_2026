import json
from bgp_models import session_factory, AiopsRouter, AiopsInterface, AiopsBgp, AiopsNeighbor, AiopsNetwork


def main():
    SessionLocal = session_factory()
    db = SessionLocal()

    # 读取bgp_plan.json
    with open("bgp_plan.json", "r", encoding="utf-8") as f:
        dev_list = json.load(f)

    for dev_data in dev_list:
        dev_name = dev_data["name"]
        exist_router = db.query(AiopsRouter).filter_by(name=dev_name).first()
        if exist_router:
            print(f"{dev_name} 已存在，跳过")
            continue

        # 新建Router对象
        router = AiopsRouter(
            name=dev_data["name"],
            host=dev_data["host"]
        )

        # 追加接口
        for if_data in dev_data["interfaces"]:
            iface = AiopsInterface(
                name=if_data["name"],
                address=if_data["address"],
                mask=if_data["mask"],
                description=if_data["description"]
            )
            router.interfaces.append(iface)

        # 新建BGP实例（1对1）
        bgp = AiopsBgp(
            local_as=dev_data["local_as"],
            router_id_value=dev_data["router_id"]
        )

        # 追加BGP邻居
        for nbr_data in dev_data["neighbors"]:
            nbr = AiopsNeighbor(
                peer_ip=nbr_data["peer_ip"],
                remote_as=nbr_data["remote_as"]
            )
            bgp.neighbors.append(nbr)

        # 宣告网段
        for net_data in dev_data["networks"]:
            net = AiopsNetwork(
                prefix=net_data["prefix"],
                mask=net_data["mask"]
            )
            bgp.networks.append(net)

        router.bgp = bgp
        db.add(router)
        db.commit()
        print(f"{dev_name} 已录入")

    # 统计所有表行数
    cnt_r = db.query(AiopsRouter).count()
    cnt_i = db.query(AiopsInterface).count()
    cnt_b = db.query(AiopsBgp).count()
    cnt_n = db.query(AiopsNeighbor).count()
    cnt_net = db.query(AiopsNetwork).count()
    print(f"Router={cnt_r}")
    print(f"Interface={cnt_i}")
    print(f"BGP={cnt_b}")
    print(f"Neighbor={cnt_n}")
    print(f"Network={cnt_net}")

    db.close()


if __name__ == "__main__":
    main()
