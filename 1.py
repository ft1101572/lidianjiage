# -*- coding: utf-8 -*-
# smm_price_daily_csv.py
# 2025最终极简版：每天运行只追加一列日期价格，CSV横表，人人爱看

import re
import time
import logging
import json
import csv
import subprocess
import traceback
import sys
import requests
import hmac
import hashlib
import base64
import urllib.parse
from datetime import datetime
from pathlib import Path

try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
except ImportError:
    print("请先安装 selenium：pip install selenium")
    exit()

# ==================== 配置 ====================
# --- 核心改动：将所有文件名转换为绝对路径 ---
SCRIPT_DIR = Path(__file__).resolve().parent
COOKIE_FILE = SCRIPT_DIR / "cookie.txt"
BASE_URL = "https://new-energy.smm.cn/new_energy/14042"
CSV_FILE = SCRIPT_DIR / "SMM电池材料价格表.csv"          # 最终输出的文件
MAPPING_FILE = SCRIPT_DIR / "product_mapping_full.json"   # 中文名 → 拼音ID 的映射（保留用于去重排序）
SCRIPT_2_PATH = SCRIPT_DIR / "2.py"  # 假设2.py在同一个目录下

COLUMNS = [
    ("15010", "锂"), ("15011", "钴"), ("15004", "正极材料"), ("15008", "磷"),
    ("15005", "碳素负极"), ("15012", "隔膜"), ("15014", "电解液"),
    ("15013", "电芯模组"), ("15009", "锂电再生"), ("15007", "镍锰"), ("15006", "其他材料")
]

today = datetime.now().strftime("%Y-%m-%d")

# ==================== 日志写入配置 ====================
LOG_FILE = SCRIPT_DIR / "smm_crawler.log"
logger = logging.getLogger('smm')
logger.setLevel(logging.INFO)
file_handler = logging.FileHandler(LOG_FILE, encoding='utf-8')
console_handler = logging.StreamHandler(sys.stdout)
formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
file_handler.setFormatter(formatter)
console_handler.setFormatter(formatter)
logger.addHandler(file_handler)
logger.addHandler(console_handler)

def my_print(*args, **kwargs):
    logger.info(" ".join(map(str, args)))

# 覆盖默认的print，让所有print直接进入日志文件
print = my_print

def load_dingtalk_robots():
    config_file = SCRIPT_DIR / "钉钉.txt"
    robots = []
    if not config_file.exists():
        logger.warning(f"找不到钉钉配置文件: {config_file}")
        return robots
    try:
        with open(config_file, 'r', encoding='utf-8') as f:
            lines = f.readlines()
        current_robot = {}
        for line in lines:
            line = line.strip()
            if not line or line.startswith('#'): continue
            if line.startswith('名称:'):
                if current_robot: robots.append(current_robot)
                current_robot = {'name': line.split('名称:', 1)[1].strip()}
            elif line.startswith('Webhook:'):
                current_robot['webhook'] = line.split('Webhook:', 1)[1].strip()
            elif line.startswith('Secret:'):
                current_robot['secret'] = line.split('Secret:', 1)[1].strip()
        if current_robot:
            robots.append(current_robot)
    except Exception as e:
        logger.error(f"读取钉钉配置文件失败: {e}")
    return robots

DINGTALK_ROBOTS = load_dingtalk_robots()

def send_error_to_dingtalk(error_msg):
    headers = {"Content-Type": "application/json"}
    data = {
        "msgtype": "markdown",
        "markdown": {
            "title": "电池材料爬虫运行失败告警",
            "text": f"### ⚠️ 电池材料爬虫运行失败告警\n\n**时间:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n**错误信息:**\n```\n{error_msg}\n```"
        }
    }
    for robot in DINGTALK_ROBOTS:
        webhook_url = robot.get("webhook")
        secret = robot.get("secret")
        if not webhook_url or not secret: continue
        try:
            timestamp = str(round(time.time() * 1000))
            secret_enc = secret.encode("utf-8")
            string_to_sign = f"{timestamp}\n{secret}"
            hmac_code = hmac.new(secret_enc, string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
            sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
            signed_url = f"{webhook_url}&timestamp={timestamp}&sign={sign}"
            requests.post(signed_url, headers=headers, json=data, timeout=10)
        except Exception as e:
            logger.error(f"钉钉告警发送失败: {e}")

# ==================== 工具函数 ====================
def load_cookies():
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception as e:
        print(f"读取 {COOKIE_FILE} 失败: {e}")
        return None

def clean_price(s):
    if not s or s in {"-", "--", ""}: return None
    num = re.sub(r"[^\d.]", "", str(s))
    return float(num) if num else None

def inject_cookies(driver, cookie_str):
    driver.get("https://www.smm.cn")
    time.sleep(2)
    count = 0
    for part in cookie_str.split(';'):
        if '=' not in part: continue
        try:
            k, v = part.strip().split('=', 1)
            driver.add_cookie({"name": k, "value": v, "domain": ".smm.cn"})
            count += 1
        except: pass
    print(f"注入 {count} 个 Cookie")

def scrape_one_category(driver, category_name):
    """返回 {“品名（规格）”: 均价} 字典"""
    try:
        WebDriverWait(driver, 15).until(
            EC.presence_of_element_located((By.XPATH, "//table[.//th[contains(text(),'品名')]]"))
        )
        data = {}
        tables = driver.find_elements(By.XPATH, "//table[.//th[contains(text(),'品名')]]")
        for table in tables:
            rows = table.find_elements(By.XPATH, ".//tr[position()>1]")
            for row in rows:
                tds = row.find_elements(By.TAG_NAME, "td")
                if len(tds) < 6: continue
                texts = [td.text.strip() for td in tds]
                if not texts[0] or any(x in texts[0] for x in ['小计','品名']): continue

                name = texts[0]
                spec = texts[1] if texts[1] not in {"", "-"} else ""
                price = clean_price(texts[4])          # 均价在第5列（索引4）
                if price is None: continue

                key = f"{name}（{spec}）" if spec else name
                data[key] = price
        print(f"  → {category_name} : {len(data)} 条")
        return data
    except Exception as e:
        print(f"  → {category_name} 失败: {e}")
        return {}

# ==================== 主程序 ====================
def main():
    print("SMM 电池材料价格采集器 → CSV横表版 2025.12.2")
    print("=" * 60)

    # 加载映射（只用来固定行顺序，美观）
    try:
        with open(MAPPING_FILE, "r", encoding="utf-8") as f:
            mapping = json.load(f)
        ordered_keys = list(mapping.keys())  # 按映射表顺序排好行
        print(f"映射表加载成功，共 {len(ordered_keys)} 个品名")
    except Exception as e:
        ordered_keys = []
        print(f"未找到或加载映射表失败: {e}，将按自然顺序排列")

    cookie_str = load_cookies()
    if not cookie_str:
        input("按回车退出..."); return

    options = Options()
    options.add_argument("--headless")                 # 可选：无头模式更快
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-blink-features=AutomationControlled")

    driver = webdriver.Chrome(options=options)

    all_prices = {}   # {"碳酸锂（电池级）": 74500, ...}

    try:
        inject_cookies(driver, cookie_str)

        for col_id, cat_name in COLUMNS:
            url = f"{BASE_URL}?column={col_id}"
            max_retries = 3
            for attempt in range(max_retries):
                try:
                    driver.get(url)
                    time.sleep(3)
                    cat_data = scrape_one_category(driver, cat_name)
                    all_prices.update(cat_data)
                    break  # 成功，跳出重试循环
                except Exception as e:
                    print(f"获取 {cat_name} 失败 (尝试 {attempt+1}/{max_retries}): {e}")
                    if attempt == max_retries - 1:
                        print(f"放弃获取 {cat_name}，达到最大重试次数。")
                    else:
                        time.sleep(3) # 失败重试前等待

        print(f"\n今日共采集到 {len(all_prices)} 个价格")

        # ==================== 写入CSV（每日追加一列） ====================
        file_exists = Path(CSV_FILE).exists()

        lines = []
        if file_exists:
            with open(CSV_FILE, "r", encoding="utf-8-sig") as rf:
                reader = csv.reader(rf)
                lines = list(reader)
        
        # 如果是第一次运行或文件为空
        if not lines:
            header = ["品名规格"] + [today]
            lines.append(header)
            # 写所有品名（按映射顺序）
            for key in ordered_keys:
                price = all_prices.get(key)
                lines.append([key, price if price is not None else ""])
            print(f"新建 {CSV_FILE} 并写入首日数据")
        else:
            # 已存在文件：只追加今天这一列
            header = lines[0]
            date_col_index = -1
            if today in header:
                date_col_index = header.index(today)
            else:
                header.append(today)
                date_col_index = len(header) - 1

            # 更新或补充价格
            key_to_row = {row[0]: row for row in lines[1:]}
            for key, price in all_prices.items():
                if key in key_to_row:
                    row = key_to_row[key]
                    # 补足空列
                    while len(row) < len(header):
                        row.append("")
                    row[date_col_index] = price if price is not None else ""
            
            # 补全因映射表更新而新增的品名
            existing_keys_in_csv = {row[0] for row in lines[1:]}
            for key in ordered_keys:
                if key not in existing_keys_in_csv:
                    new_row = [key] + [""] * (len(header) -1)
                    new_row[date_col_index] = all_prices.get(key, "")
                    lines.append(new_row)
        
        # 写回文件
        with open(CSV_FILE, "w", newline="", encoding="utf-8-sig") as wf:
            writer = csv.writer(wf)
            writer.writerows(lines)

        print(f"\n成功更新今日（{today}）价格到 {CSV_FILE}")
        print("=" * 60)

        # ==================== 自动运行 2.py ====================
        logging.info("数据采集完成，现在开始自动运行 2.py 分析脚本...")
        try:
            # --- 核心改动：使用绝对路径运行2.py ---
            subprocess.run(["python", str(SCRIPT_2_PATH)], check=True, shell=True)
            logging.info("2.py 脚本运行成功。")
        except FileNotFoundError:
            logging.error(f"错误：找不到 'python' 命令或脚本 '{SCRIPT_2_PATH}'。请确保 Python 已安装并配置在系统 PATH 中。")
        except subprocess.CalledProcessError as e:
            logging.error(f"2.py 脚本运行失败，返回码: {e.returncode}")
            # 如果需要，可以打印详细的错误输出
            # print(e.stdout)
            # print(e.stderr)

    except Exception as e:
        error_trace = traceback.format_exc()
        print("运行出错：", error_trace)
        # 截取报错堆栈最后500个字符防止推文过长
        send_error_to_dingtalk(f"抓取流程发生异常: {e}\n{error_trace[-500:]}")
    finally:
        driver.quit()
        # 在计划任务中，自动退出而不是等待输入
        # input("\n全部流程运行结束，按回车退出...")
        print("\n全部流程运行结束，程序将自动退出。")


if __name__ == "__main__":
    main()
