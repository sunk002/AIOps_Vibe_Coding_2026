"""第5天 · 任务2：支持“间隔”和“定时”双模式的配置监控程序。"""
import hashlib
import re
import time
import os
import sys
import datetime

# ================= 解决跨文件夹导入问题 =================
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
day04_path = os.path.join(parent_dir, 'ai-coding-day04')
if day04_path not in sys.path:
    sys.path.append(day04_path)
# ========================================================

from day04_01_multicmd import qytang_multicmd
from day05_01_router_model import RouterConfig, Session

# ================= 核心配置区 =================
DEVICES = [

    {'ip': '172.19.11.140', 'port': 2231, 'username': 'admin', 'password': 'Cisc0123'},
    {'ip': '172.19.11.140', 'port': 2232, 'username': 'admin', 'password': 'Cisc0123'},

]

# 模式选择开关：
# 设为 'interval' 表示按固定秒数间隔采集
# 设为 'daily'    表示每天定时采集
RUN_MODE = 'interval'   

# 若 RUN_MODE == 'interval'，则按此秒数间隔执行
INTERVAL_SECONDS = 5    

# 若 RUN_MODE == 'daily'，则按此时间执行（24小时制，如 "01:00"）
DAILY_TIME = "01:00"    
# ==============================================

def device_key(dev):
    return f"{dev['ip']}:{dev['port']}"

def get_show_run(dev):
    """获取配置并计算 hash"""
    raw = qytang_multicmd(
        dev['ip'], dev['username'], dev['password'],
        ['terminal length 0', 'show running-config'],
        verbose=False,        # 关键字传参，避免位置错误
        port=dev['port'],
    )
    match = re.search(r'^(hostname[^\r\n]*\r?\n.*?^end)[ \t]*\r?$', raw,
                      flags=re.MULTILINE | re.DOTALL)
    if match is None:
        raise ValueError('没有收到从hostname到独立end行的完整配置，停止本次备份')
    config = match.group(1)
    config_hash = hashlib.sha256(config.encode('utf-8')).hexdigest()
    return config, config_hash

def save_config(host_key, config, config_hash):
    """写入数据库"""
    with Session() as session:
        record = RouterConfig(router_ip=host_key,
                              router_config=config,
                              config_hash=config_hash)
        session.add(record)
        session.commit()

def get_latest_two_hashes(host_key):
    """查询最近两条记录"""
    with Session() as session:
        results = (session.query(RouterConfig)
                   .filter(RouterConfig.router_ip == host_key)
                   .order_by(RouterConfig.id.desc())
                   .limit(2)
                   .all())
        return results

def check_one(dev):
    """采集并检测单台设备"""
    key = device_key(dev)
    try:
        config, config_hash = get_show_run(dev)
        save_config(key, config, config_hash)
        records = get_latest_two_hashes(key)

        if len(records) < 2:
            print(f"[{key}] 首次采集，本次采集的HASH:{config_hash}")
        elif records[0].config_hash == records[1].config_hash:
            print(f"[{key}] 本次采集的HASH:{config_hash}")
        else:
            print(f"[{key}] ==========配置发生变化==========")
            print(f"[{key}]   THE MOST RECENT HASH  {records[0].config_hash}")
            print(f"[{key}]   THE LAST HASH         {records[1].config_hash}")
    except Exception as exc:
        print(f"[{key}] [!] 采集失败，跳过本轮：{exc}")

def get_seconds_until(target_time_str):
    """计算当前时间距离下一次目标时刻（如 01:00）的秒数"""
    target_hour, target_minute = map(int, target_time_str.split(':'))
    now = datetime.datetime.now()
    target = now.replace(hour=target_hour, minute=target_minute, second=0, microsecond=0)
    
    # 如果今天的目标时间已经过了，就顺延到明天
    if now >= target:
        target += datetime.timedelta(days=1)
        
    return (target - now).total_seconds()

if __name__ == '__main__':
    if RUN_MODE == 'interval':
        print(f"[*] 监控程序已启动。模式：固定间隔采集，间隔 {INTERVAL_SECONDS} 秒。")
    elif RUN_MODE == 'daily':
        print(f"[*] 监控程序已启动。模式：每日定时采集，时间 {DAILY_TIME}。")
    else:
        print(f"[!] 错误：未知的 RUN_MODE '{RUN_MODE}'，请检查配置。")
        sys.exit(1)

    try:
        while True:
            # 打印每次开始执行的时间（对定时任务很关键，方便查日志）
            now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            print(f"\n[{now_str}] ---------- 开始新一轮采集 ----------")
            
            # 遍历所有设备
            for dev in DEVICES:
                check_one(dev)
            
            # 任务执行完后，根据模式决定休眠多久
            if RUN_MODE == 'interval':
                time.sleep(INTERVAL_SECONDS)
                
            elif RUN_MODE == 'daily':
                sleep_sec = get_seconds_until(DAILY_TIME)
                next_run = datetime.datetime.now() + datetime.timedelta(seconds=sleep_sec)
                print(f"[*] 本轮结束，休眠中... 将于 {next_run.strftime('%Y-%m-%d %H:%M:%S')} 启动下一轮。")
                time.sleep(sleep_sec)
                
    except KeyboardInterrupt:
        print("\n[*] 已手动停止监控。")