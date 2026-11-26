# day01_02_rotate.py
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

# 脚本同级目录
BASE_DIR = Path(__file__).resolve().parent
BACKUP_DIR = BASE_DIR / 'backup'

KEEP_SECONDS = 15   # 超过 15 秒视为过期
INTERVAL = 3        # 每 3 秒生成一份

# 启动检查：已存在则报错停止，原有内容保持不变
if BACKUP_DIR.exists():
    raise SystemExit(f"错误：{BACKUP_DIR} 已存在，程序停止，原有内容保持不变。")

BACKUP_DIR.mkdir()

records = {}  # {文件名: 生成时间}

print("开始模拟备份；按 Ctrl+C 停止并清理")

try:
    while True:
        now = datetime.now()

        # 1. 生成一份新备份
        filename = f"backup_{now.strftime('%Y-%m-%d_%H-%M-%S')}.txt"
        (BACKUP_DIR / filename).write_text(
            f"模拟备份文件\n生成时间: {now.strftime('%Y-%m-%d %H:%M:%S')}\n",
            encoding='utf-8',
        )
        records[filename] = now
        print(f"[+] 创建备份: {filename}")

        # 2. 删除生成时间距当前超过 15 秒的旧文件
        for name, created in list(records.items()):
            if now - created > timedelta(seconds=KEEP_SECONDS):
                (BACKUP_DIR / name).unlink()
                del records[name]
                print(f"[-] 删除过期备份: {name}")

        # 3. 打印当轮保留列表（按文件名排序）
        keep = sorted(records.keys())
        print("保留列表: " + ", ".join(keep))

        # 4. 等待下一轮
        time.sleep(INTERVAL)

except KeyboardInterrupt:
    print("收到 Ctrl+C")

finally:
    shutil.rmtree(BACKUP_DIR)
    print("backup/ 目录已清理")