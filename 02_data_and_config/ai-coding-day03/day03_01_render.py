import sys
from pathlib import Path
# 把 ai-coding-day02 目录加入Python搜索路径
sys.path.append(str(Path(__file__).parent.parent / "ai-coding-day02"))

from bgp_models import AiopsRouter, session_factory
from jinja2 import Environment, FileSystemLoader


def main():
    SessionLocal = session_factory()
    session = SessionLocal()

    # Jinja2 加载模板目录；trim_blocks 去掉块标签后的空行
    template_dir = Path(__file__).parent / "templates"
    env = Environment(
        loader=FileSystemLoader(template_dir),              #告诉 Jinja2 去 templates/ 目录找 .j2 文件
        trim_blocks=True,                                  #删除 {% ... %} 块标签后面的换行，避免渲染出多余空行
        lstrip_blocks=True,                                #删除块标签前面的空白（缩进）
    )
    tpl_intf = env.get_template("interfaces.j2")
    tpl_bgp = env.get_template("bgp.j2")

    routers = session.query(AiopsRouter).order_by(AiopsRouter.name).all()     #去数据库查询所有路由器

    for idx, r in enumerate(routers):                      #enumerate(routers)，返回一个元组(idx, r)，idx是索引，r是路由器对象
        print(f"{r.name} AS{r.bgp.local_as} 配置已生成")   
        # 渲染接口部分
        out_intf = tpl_intf.render(interfaces=r.interfaces)          #把接口列表传给模板，渲染后输出
        print(out_intf)
        # 渲染BGP部分
        out_bgp = tpl_bgp.render(bgp=r.bgp)
        print(out_bgp)
        if idx < len(routers) - 1:
            print()

    session.close()

if __name__ == "__main__":
    main()
