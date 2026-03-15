# -*- coding: utf-8 -*-
import pandas as pd
import requests
import subprocess
import hmac
import hashlib
import base64
import urllib.parse
import time
import re
import os
import json
import logging
import shutil
import sys

# ==================== 日志写入配置 ====================
script_dir = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(script_dir, "smm_analysis.log")
logger = logging.getLogger('smm_analysis')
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

print = my_print

# Global variable to track if flash mode is active
gemini_model_override = None

MAPPING_FILE = os.path.join(script_dir, "product_mapping_full.json") # Use the new full mapping

# ==================== 钉钉配置读取 ====================
def load_dingtalk_robots():
    config_file = os.path.join(script_dir, "钉钉.txt")
    robots = []
    if not os.path.exists(config_file):
        print(f"找不到钉钉配置文件: {config_file}")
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
        print(f"成功从 钉钉.txt 加载了 {len(robots)} 个机器人配置。")
    except Exception as e:
        print(f"读取钉钉配置文件失败: {e}")
    return robots

DINGTALK_ROBOTS = load_dingtalk_robots()


# Load the product mapping at the start
try:
    with open(MAPPING_FILE, 'r', encoding='utf-8') as f:
        product_mapping = json.load(f)
except FileNotFoundError:
    print(f"错误: 映射文件 {MAPPING_FILE} 未找到。")
    product_mapping = {}
except json.JSONDecodeError:
    print(f"错误: 无法解析映射文件 {MAPPING_FILE}。")
    product_mapping = {}


# ==================== 配置区 - 关键材料定义 ====================
KEY_MATERIALS_TARGETS = [
    # The 'id' must match a value in product_mapping_full.json
    {"name": "4.4V钴酸锂",       "id": "gu-suan-li-co-60-4-4v", "unit_conversion_factor": 1000},
    {"name": "电池级碳酸锂",     "id": "dian-chi-ji-tan-suan-li-li2co3-99-5", "unit_conversion_factor": 1000},
    {"name": "电解液(铁锂储能)", "id": "dian-jie-ye-tie-li-chu-neng-yong", "unit_conversion_factor": 1000},
    {"name": "隔膜(湿法7μm)",     "id": "shi-fa-ji-mo-7mm", "unit_conversion_factor": 1},
    {"name": "5系三元正极",       "id": "5-xi-san-yuan-cai-liao-duo-jing-xiao-fei-xing", "unit_conversion_factor": 1000},
    {"name": "8系三元正极",       "id": "8-xi-san-yuan-cai-liao-duo-jing-dong-li-xing", "unit_conversion_factor": 1000},
    {"name": "方形储能电芯(280Ah)", "id": "fang-xing-lin-suan-tie-li-dian-chi-zhou-chu-neng-xing-280ah", "unit_conversion_factor": 1},
    {"name": "18650电池(3.5Ah)", "id": "811-yuan-zhu-18650-san-yuan-dian-xin-zhou-3-5ah", "unit_conversion_factor": 1},
    {"name": "磷酸铁锂（动力型压实密度≥2.55g/cm³）", "id": "lin-suan-tie-li-dong-li-xing-ya-shi-mi-du-2-55g-cm3", "unit_conversion_factor": 1000},
    {"name": "中端消费人造石墨（比容量≥345mAh/g，充电倍率>1.5C)", "id": "zhong-duan-xiao-fei-ren-zao-shi-mo-bi-rong-liang-345mah-g-chong-dian-bei-lv-1-5c", "unit_conversion_factor": 1000},
]

def call_gemini_cli(prompt):

    global gemini_model_override

    gemini_exe_path = shutil.which('gemini')
    if not gemini_exe_path:
        return "Gemini CLI命令未找到。请确保'gemini'命令已安装并配置到系统PATH中。"

    models_to_try = ["gemini-2.5-pro", "gemini-2.5-flash"]
    if gemini_model_override:
        models_to_try = [gemini_model_override] + [m for m in models_to_try if m != gemini_model_override]

    for model in models_to_try:
        try:
            command = [gemini_exe_path, "--model", model, "ask"]
            result = subprocess.run(
                command,
                input=prompt,
                capture_output=True,
                text=True,
                check=True,
                encoding='utf-8'
            )
            gemini_model_override = model
            return result.stdout.strip()
        except subprocess.CalledProcessError as e:
            error_message = e.stderr.lower()
            print(f"Error calling Gemini CLI with model {model}: {e}\nStderr: {e.stderr}")
            if "quota exceeded" in error_message or "rate limit" in error_message or "api limit" in error_message:
                print(f"API exhaustion detected for model {model}. Attempting to switch to flash mode.")
                gemini_model_override = "gemini-2.5-flash"
                if model == "gemini-2.5-flash":
                    return f"Gemini CLI调用失败 (Flash模式也已耗尽或出错): {e.stderr}"
                continue
            else:
                return f"Gemini CLI调用失败: {e.stderr}"
        except Exception as e:
            return f"调用Gemini CLI时发生未知错误: {e}"
    return "Gemini CLI调用失败: 所有尝试的模型都未能成功。"

def send_to_dingtalk(content):
    """
    支持向多个钉钉机器人发送消息。
    """
    if not DINGTALK_ROBOTS:
        print("DingTalk configuration list is empty.")
        return

    headers = {"Content-Type": "application/json"}
    data = {"msgtype": "markdown", "markdown": {"title": "电池材料价格分析", "text": content}}

    for robot in DINGTALK_ROBOTS:
        webhook_url = robot.get("webhook")
        secret = robot.get("secret")
        name = robot.get("name", "Unknown Robot")

        if not webhook_url or not secret:
            print(f"Skipping {name}: Webhook URL or Secret is missing.")
            continue

        try:
            timestamp = str(round(time.time() * 1000))
            secret_enc = secret.encode("utf-8")
            string_to_sign = f"{timestamp}\n{secret}"
            hmac_code = hmac.new(secret_enc, string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
            sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
            
            # Construct the final signed URL
            if "?" in webhook_url:
                signed_url = f"{webhook_url}&timestamp={timestamp}&sign={sign}"
            else:
                signed_url = f"{webhook_url}?timestamp={timestamp}&sign={sign}"

            response = requests.post(signed_url, headers=headers, json=data, timeout=10)
            response.raise_for_status()
            
            # Check DingTalk specific error response
            res_json = response.json()
            if res_json.get("errcode") == 0:
                print(f"DingTalk notification sent successfully to [{name}].")
            else:
                print(f"Failed to send to [{name}]. Error: {res_json.get('errmsg')}")

        except requests.exceptions.RequestException as e:
            print(f"Network error sending to [{name}]: {e}")
        except Exception as e:
            print(f"Unknown error sending to [{name}]: {e}")

def analyze_price_trends(df):
    """分析价格趋势，按绝对值排序找到基于周变动的Top 5涨跌幅。"""
    if df.shape[1] < 2: return None
    
    latest_date = df.columns[0]
    
    # Find the closest date to one week ago
    week_ago_target = latest_date - pd.DateOffset(days=7)
    prev_date = None
    # Find the first date in the columns that is on or before the target date
    for date in df.columns:
        if date <= week_ago_target:
            prev_date = date
            break
            
    if prev_date is None:
        print("Warning: Not enough data for a weekly comparison. Skipping trend analysis.")
        return None

    # Ensure columns are numeric, coercing errors
    latest_prices = pd.to_numeric(df[latest_date], errors='coerce')
    prev_prices = pd.to_numeric(df[prev_date], errors='coerce')

    analysis_df = pd.DataFrame({
        'Latest Price': latest_prices,
        'Previous Price': prev_prices
    })
    
    analysis_df['Change'] = analysis_df['Latest Price'] - analysis_df['Previous Price']
    # Replace inf/-inf with 0 for percentage change calculation
    analysis_df['% Change'] = ((analysis_df['Change'] / analysis_df['Previous Price']).replace([float('inf'), -float('inf')], 0)) * 100
    
    analysis_df.fillna({'Change': 0, '% Change': 0}, inplace=True)
    
    # Sort by absolute change ('Change') instead of '% Change'
    top_gainers = analysis_df[analysis_df['Change'] > 0].sort_values(by='Change', ascending=False).head(5)
    top_losers = analysis_df[analysis_df['Change'] < 0].sort_values(by='Change', ascending=True).head(5)
    
    return latest_date, prev_date, top_gainers, top_losers

def analyze_price_trends_monthly(df):
    """分析价格趋势，按绝对值排序找到基于月变动的Top 5涨跌幅。"""
    if df.shape[1] < 2: return None
    
    latest_date = df.columns[0]
    
    # Find the closest date to one month ago
    month_ago_target = latest_date - pd.DateOffset(months=1)
    prev_date = None
    # Find the first date in the columns that is on or before the target date
    for date in df.columns:
        if date <= month_ago_target:
            prev_date = date
            break
            
    if prev_date is None:
        # If no data is available for a month, use the earliest data
        prev_date = df.columns[-1]

    # Ensure columns are numeric, coercing errors
    latest_prices = pd.to_numeric(df[latest_date], errors='coerce')
    prev_prices = pd.to_numeric(df[prev_date], errors='coerce')

    analysis_df = pd.DataFrame({
        'Latest Price': latest_prices,
        'Previous Price': prev_prices
    })
    
    analysis_df['Change'] = analysis_df['Latest Price'] - analysis_df['Previous Price']
    # Replace inf/-inf with 0 for percentage change calculation
    analysis_df['% Change'] = ((analysis_df['Change'] / analysis_df['Previous Price']).replace([float('inf'), -float('inf')], 0)) * 100
    
    analysis_df.fillna({'Change': 0, '% Change': 0}, inplace=True)
    
    # Sort by absolute change ('Change') instead of '% Change'
    top_gainers = analysis_df[analysis_df['Change'] > 0].sort_values(by='Change', ascending=False).head(5)
    top_losers = analysis_df[analysis_df['Change'] < 0].sort_values(by='Change', ascending=True).head(5)
    
    return latest_date, prev_date, top_gainers, top_losers


def format_movers_report(top_gainers, top_losers):
    """新增：将Top 5涨跌幅格式化为Markdown报告。"""
    # Create a reverse mapping from pinyin_id to Chinese name
    id_to_name_map = {v: k for k, v in product_mapping.items()}
    
    report_lines = ["\n\n---\n\n**市场价格周变动排行**"]
    
    # Format Top 5 Gainers
    report_lines.append("\n**涨价排行 TOP 5**")
    if not top_gainers.empty:
        for pinyin_id, row in top_gainers.iterrows():
            name = id_to_name_map.get(pinyin_id, pinyin_id)
            price_str = f"{row['Latest Price']:.2f}"
            change_str = f"+{row['Change']:.2f}"
            percent_str = f"{row['% Change']:+.2f}%"
            report_lines.append(f"- **{name}**: {price_str} ({change_str} / {percent_str})")
    else:
        report_lines.append("- 无明显上涨品种")

    # Format Top 5 Losers
    report_lines.append("\n**降价排行 TOP 5**")
    if not top_losers.empty:
        for pinyin_id, row in top_losers.iterrows():
            name = id_to_name_map.get(pinyin_id, pinyin_id)
            price_str = f"{row['Latest Price']:.2f}"
            change_str = f"{row['Change']:.2f}"
            percent_str = f"{row['% Change']:.2f}%"
            report_lines.append(f"- **{name}**: {price_str} ({change_str} / {percent_str})")
    else:
        report_lines.append("- 无明显下跌品种")
        
    return "\n".join(report_lines)

def format_movers_report_monthly(top_gainers, top_losers):
    """新增：将Top 5涨跌幅格式化为Markdown报告。"""
    # Create a reverse mapping from pinyin_id to Chinese name
    id_to_name_map = {v: k for k, v in product_mapping.items()}
    
    report_lines = ["\n\n---\n\n**市场价格月变动排行**"]
    
    # Format Top 5 Gainers
    report_lines.append("\n**涨价排行 TOP 5**")
    if not top_gainers.empty:
        for pinyin_id, row in top_gainers.iterrows():
            name = id_to_name_map.get(pinyin_id, pinyin_id)
            price_str = f"{row['Latest Price']:.2f}"
            change_str = f"+{row['Change']:.2f}"
            percent_str = f"{row['% Change']:+.2f}%"
            report_lines.append(f"- **{name}**: {price_str} ({change_str} / {percent_str})")
    else:
        report_lines.append("- 无明显上涨品种")

    # Format Top 5 Losers
    report_lines.append("\n**降价排行 TOP 5**")
    if not top_losers.empty:
        for pinyin_id, row in top_losers.iterrows():
            name = id_to_name_map.get(pinyin_id, pinyin_id)
            price_str = f"{row['Latest Price']:.2f}"
            change_str = f"{row['Change']:.2f}"
            percent_str = f"{row['% Change']:.2f}%"
            report_lines.append(f"- **{name}**: {price_str} ({change_str} / {percent_str})")
    else:
        report_lines.append("- 无明显下跌品种")
        
    return "\n".join(report_lines)


def get_key_materials_prices(df):
    """
    Extracts and formats prices into a Markdown list, with detailed comparisons.
    """
    price_lines = ["**核心材料价格**"]
    all_dates = df.columns
    latest_date_col = all_dates[0]

    for target in KEY_MATERIALS_TARGETS:
        target_id = target.get("id")
        
        if target_id and target_id in df.index:
            price_series = df.loc[target_id].dropna() # Drop NA for easier processing
            
            if price_series.empty:
                price_lines.append(f"**{target['name']}**: - (无价格数据)")
                continue

            last_valid_date = price_series.index[0]
            price = price_series.iloc[0]
            
            conversion_factor = target.get("unit_conversion_factor", 1)
            converted_price = price / conversion_factor if conversion_factor != 0 else price
            
            # Unit assignment logic
            unit_str = "" # Initialize empty to avoid confusion
            if conversion_factor == 1000:
                unit_str = "元/千克"
            elif '18650' in target['name']:
                unit_str = "元/只"
            elif "dian-xin" in target_id or "dian-chi" in target_id:
                unit_str = "元/Wh"
            elif "mo" in target_id and conversion_factor == 1: # Only assign "元/平米" if factor is 1 (original case)
                unit_str = "元/平米"
            elif conversion_factor == 1: # Default for factor 1, if not handled above
                unit_str = "元/吨"
            else: # Fallback for any other unexpected conversion factors
                unit_str = "元/未知单位"

            comparison_texts = []
            
            # Find previous day's price
            if len(price_series) > 1:
                prev_price = price_series.iloc[1]
                daily_change_pct = ((price - prev_price) / prev_price) * 100
                comparison_texts.append(f"较前日: {daily_change_pct:+.2f}%")

            # Find week-ago price
            week_ago_target = last_valid_date - pd.DateOffset(days=7)
            week_ago_series = price_series[price_series.index <= week_ago_target]
            if not week_ago_series.empty:
                week_ago_price = week_ago_series.iloc[0]
                weekly_change_pct = ((price - week_ago_price) / week_ago_price) * 100
                comparison_texts.append(f"较一周前: {weekly_change_pct:+.2f}%")

            # Find month-ago price or earliest
            month_ago_target = last_valid_date - pd.DateOffset(months=1)
            month_ago_series = price_series[price_series.index <= month_ago_target]
            if not month_ago_series.empty:
                month_ago_price = month_ago_series.iloc[0]
                monthly_change_pct = ((price - month_ago_price) / month_ago_price) * 100
                comparison_texts.append(f"较一月前: {monthly_change_pct:+.2f}%")
            elif len(price_series) > 1: # Fallback to earliest if no month-ago data
                earliest_price = price_series.iloc[-1]
                earliest_date = price_series.index[-1]
                earliest_change_pct = ((price - earliest_price) / earliest_price) * 100
                comparison_texts.append(f"较最早({earliest_date.strftime('%m-%d')}): {earliest_change_pct:+.2f}%")

            comparison_str = f" ({', '.join(comparison_texts)})" if comparison_texts else ""
            date_remark = f" ({last_valid_date.strftime('%m月%d日')})" if last_valid_date.date() != latest_date_col.date() else ""

            price_lines.append(f"**{target['name']}**: {converted_price:.2f} {unit_str}{date_remark}{comparison_str}")
        else:
            price_lines.append(f"**{target['name']}**: - (未找到)")
            
    return "\n\n".join(price_lines)

def get_focused_analysis_prompt(df, latest_date, prev_date, top_gainers, top_losers):
    """
    Generates a detailed, data-driven prompt for Gemini CLI using English IDs.
    """
    FOCUSED_MATERIALS = [
        {"name": "钴酸锂", "id": "gu-suan-li-co-60-4-4v"},
        {"name": "电池级碳酸锂", "id": "dian-chi-ji-tan-suan-li-li2co3-99-5"},
        {"name": "电解液(铁锂储能)", "id": "dian-jie-ye-tie-li-chu-neng-yong"},
        {"name": "隔膜(湿法7μm)", "id": "shi-fa-ji-mo-7mm"},
        {"name": "5系三元正极", "id": "5-xi-san-yuan-cai-liao-duo-jing-xiao-fei-xing"},
        {"name": "8系三元正极", "id": "8-xi-san-yuan-cai-liao-duo-jing-dong-li-xing"},
        {"name": "方形储能电芯(280Ah)", "id": "fang-xing-lin-suan-tie-li-dian-chi-zhou-chu-neng-xing-280ah"},
        {"name": "18650电池(3.5Ah)", "id": "811-yuan-zhu-18650-san-yuan-dian-xin-zhou-3-5ah"},
    ]

    focused_data_str = ""
    for material in FOCUSED_MATERIALS:
        price_series = None
        target_id = material.get("id")
        
        if target_id and target_id in df.index:
            price_series = df.loc[target_id]

        if price_series is not None and not price_series.empty:
            latest_price = price_series.get(latest_date)
            prev_price = price_series.get(prev_date)
            
            conversion_factor = 1
            for t in KEY_MATERIALS_TARGETS:
                if t['name'] == material['name']:
                    conversion_factor = t.get("unit_conversion_factor", 1)
                    break

            converted_latest_price = latest_price / conversion_factor if pd.notna(latest_price) and conversion_factor != 0 else latest_price
            converted_prev_price = prev_price / conversion_factor if pd.notna(prev_price) and conversion_factor != 0 else prev_price

            change_str = "N/A"
            if pd.notna(converted_latest_price) and pd.notna(converted_prev_price) and converted_prev_price != 0:
                change_pct = ((converted_latest_price - converted_prev_price) / converted_prev_price) * 100
                change_str = f"{change_pct:+.2f}%"

            latest_price_str = f"{converted_latest_price:.2f}" if pd.notna(converted_latest_price) else "N/A"
            prev_price_str = f"{converted_prev_price:.2f}" if pd.notna(converted_prev_price) else "N/A"

            focused_data_str += (
                f"\n- **{material['name']}**:\n"
                f"  - 最新价格 ({latest_date.date()}): {latest_price_str}\n"
                f"  - 前期价格 ({prev_date.date()}): {prev_price_str}\n"
                f"  - 变动: {change_str}"
            )
        else:
            focused_data_str += f"\n- **{material['name']}**: 未找到数据"
    
    prompt = (
        "你是一位专业的电池材料数据分析师。请严格根据下方提供的近期价格数据，撰写一份简明的市场数据解读报告。\n"
        "**数据来源**：SMM电池材料价格表.csv\n"
        "**禁止**引用任何此数据之外的信息（例如宏观经济、新闻、政策、假设的供需关系等）。你的分析必须完全基于以下数字。\n\n"
        "**报告应包含以下内容**：\n"
        "1.  **关键材料价格变动总结**：总结下方“重点关注材料”的价格变动情况，并结合新增的日环比和月环比数据（如有），指出其短期和中期的波动方向。\n"
        "2.  **市场广度分析**：基于“市场整体涨跌幅概览”中的涨幅和跌幅Top 5榜单，评价市场的整体趋势。是普涨、普跌，还是结构性分化？\n"
        "3.  **数据驱动的观察**：从所有提供的数据中发掘出最值得关注的现象。例如，是否有某个材料的波动特别剧烈？涨跌幅榜单是否集中在某一类材料中？\n\n"
        "**你的任务是解读数据，而不是预测未来或提供外部咨询。**\n\n"
        "--- 数据如下 ---\n\n"
        f"**时间周期**：{prev_date.date()} → {latest_date.date()}\n\n"
        f"**重点关注材料价格数据**：{focused_data_str}\n\n"
        "**市场整体涨跌幅概览**：\n"
        f"【涨幅TOP5】\n{top_gainers[['Change', '% Change']].to_string()}\n\n"
        f"【跌幅TOP5】\n{top_losers[['Change', '% Change']].to_string()}\n\n"
        "--- 数据解读报告 ---\n"
    )
    return prompt

def main():
    csv_path = os.path.join(script_dir, "SMM电池材料价格表.csv")
    try:
        df_wide = pd.read_csv(csv_path, encoding="utf-8-sig")
        logging.info(f"成功从 '{csv_path}' 读取数据。")
        
        # Standardize date formats in columns by replacing '/' with '-'
        df_wide.columns = [col.replace('/', '-') for col in df_wide.columns]

        df_long = df_wide.melt(
            id_vars=['品名规格'],
            var_name='date',
            value_name='avg_price'
        )
        df_long.rename(columns={'品名规格': 'chinese_name'}, inplace=True)
        
        df_long.dropna(subset=['avg_price'], inplace=True)
        # Handle non-date columns that might get melted
        df_long = df_long[pd.to_datetime(df_long['date'], errors='coerce').notna()]
        df_long['date'] = pd.to_datetime(df_long['date'])
        
        df_long['product_key'] = df_long['chinese_name'].map(product_mapping)
        
        unmapped = df_long[df_long['product_key'].isna()]
        if not unmapped.empty:
            logging.warning(f"{len(unmapped['chinese_name'].unique())} 个品名在映射文件中未找到，将被忽略。")
            df_long.dropna(subset=['product_key'], inplace=True)

        df = df_long.pivot(index='product_key', columns='date', values='avg_price')
        df.index.name = 'Item'

    except FileNotFoundError:
        print(f"错误: 数据文件 '{csv_path}' 或映射文件 '{MAPPING_FILE}' 未找到。")
        return
    except Exception as e:
        print(f"处理数据文件时出错: {e}")
        import traceback
        traceback.print_exc()
        return

    df = df.reindex(sorted(df.columns, reverse=True), axis=1)

    # Diagnostic print to show the latest date detected
    if not df.empty:
        print(f"检测到最新数据日期为: {df.columns[0].date()}")

    price_table = get_key_materials_prices(df)
    
    movers_report = ""
    movers_report_monthly = ""
    prompt = ""
    result = analyze_price_trends(df)
    result_monthly = analyze_price_trends_monthly(df)
    
    if result:
        latest_date, prev_date, top_gainers, top_losers = result
        movers_report = format_movers_report(top_gainers, top_losers)
        prompt = get_focused_analysis_prompt(df, latest_date, prev_date, top_gainers, top_losers)
    else:
        latest = df.columns[0]
        prompt = (
            "请基于如下当日电池材料价格快照概述形势、热点和风险（用中文）：\n"
            f"{df[latest].dropna().sort_values(ascending=False).head(10).to_string()}"
        )

    if result_monthly:
        _, _, top_gainers_monthly, top_losers_monthly = result_monthly
        movers_report_monthly = format_movers_report_monthly(top_gainers_monthly, top_losers_monthly)
    
    analysis = call_gemini_cli(prompt)
    
    final_message = f"{price_table}{movers_report}{movers_report_monthly}\n\n---\n\n**AI市场分析:**\n{analysis}"
    
    # Send to all configured DingTalk robots
    print("\n--- 发送到钉钉的消息 ---\n", final_message)
    send_to_dingtalk(final_message)

    # --- 新增功能：保存报告为HTML文件 ---
    if result: # Only save if there is data to process
        latest_date, _, _, _ = result
        output_dir = r"C:\Users\1\Desktop\每日更新"
        os.makedirs(output_dir, exist_ok=True)
        
        # 格式化文件名
        file_name = f"{latest_date.strftime('%Y%m%d')}-价格.html"
        file_path = os.path.join(output_dir, file_name)

        # 将Markdown简单转换为HTML
        # 1. 转换加粗 **text** -> <strong>text</strong>
        html_content = re.sub(r'\*\*(.*?)\*\*', r'<strong>\1</strong>', final_message)
        # 2. 转换换行 \n -> <br>
        html_content = html_content.replace('\n', '<br>')

        # 创建完整的HTML文档
        html_template = f"""
<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>电池材料价格分析 - {latest_date.strftime('%Y-%m-%d')}</title>
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", sans-serif;
            line-height: 1.6;
            color: #333;
            max-width: 800px;
            margin: 20px auto;
            padding: 0 20px;
            background-color: #f9f9f9;
        }}
        strong {{
            color: #000;
        }}
        br {{
            display: block;
            margin-bottom: 0.75em;
            content: "";
        }}
    </style>
</head>
<body>
    {html_content}
</body>
</html>
"""
        # 写入文件
        try:
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(html_template)
            print(f"\n报告已成功保存为HTML文件: {file_path}")
        except Exception as e:
            print(f"\n保存HTML文件时出错: {e}")

if __name__ == "__main__":
    main()
