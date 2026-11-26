# day01_01_audit.py
import shutil
from pathlib import Path

# 给定输入（保持原样）
files = {
    'R1_config.txt': 'hostname R1\ninterface GigabitEthernet0/0\n shutdown\ninterface GigabitEthernet0/1\n no shutdown\n',
    'R2_config.txt': 'hostname R2\ninterface GigabitEthernet0/0\n no shutdown\ninterface GigabitEthernet0/1\n no shutdown\n',
    'R3_config.txt': 'hostname R3\ninterface GigabitEthernet0/0\n no shutdown\ninterface GigabitEthernet0/1\n no shutdown\n',
    'SW1_config.txt': 'hostname SW1\ninterface Vlan1\n shutdown\ninterface GigabitEthernet0/1\n no shutdown\n',
}

# 脚本同级目录下的 backup 目录
base_dir = Path(__file__).resolve().parent  #解析当前py文件绝对路径的上一级目录
backup_dir = base_dir / 'backup'   #拼接backup路径，与当前py文件目录同级。

# 若 backup 已存在，报错停止，原有内容保持不变
if backup_dir.exists():
    raise SystemExit(f"错误：{backup_dir} 已存在，程序停止，原有内容保持不变。")

backup_dir.mkdir()  #创建backup文件夹

try:
    # 1. 生成 4 份模拟配置文件
    for name, content in files.items():
        (backup_dir / name).write_text(content, encoding='utf-8')

    # 2. 按文件名排序，逐行比较，只匹配独立的 shutdown 命令
    hit_files = []
    for name in sorted(files.keys()):
        text = (backup_dir / name).read_text(encoding='utf-8')
        for line in text.splitlines():
            if line.strip() == 'shutdown':   # no shutdown 不匹配
                hit_files.append(name)
                break

    # 3. 输出结果
    print("发现包含 shutdown 接口的设备配置文件:")
    for name in hit_files:
        print(name)
finally:
    # 4. 清理临时目录
    shutil.rmtree(backup_dir)
    print("backup/ 目录已清理")