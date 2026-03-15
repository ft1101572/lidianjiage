
import sqlite3
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

DB_FILE = "smm_battery_prices_all_en.db"
PRODUCT_ID = "gu-suan-li-co-60-4-4v"
CORRECT_PRICE = 377000
DATE = "2025-12-02"

def update_price():
    """
    Connects to the database and manually updates a specific price entry.
    """
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()

        # Construct the date string to match how it's stored
        date_str = f"{DATE} 00:00:00"

        print(f"--- 正在更新数据库 ---")
        print(f"目标产品: {PRODUCT_ID}")
        print(f"目标日期: {DATE}")
        print(f"目标价格: {CORRECT_PRICE}")

        # First, check the old value
        cursor.execute("SELECT avg_price FROM prices WHERE product_key = ? AND date = ?", (PRODUCT_ID, date_str))
        result = cursor.fetchone()
        if result:
            print(f"找到记录。旧价格是: {result[0]}")
        else:
            print("警告: 未找到匹配的记录。将尝试插入新记录。")

        # Use a direct UPDATE statement since we know the row exists.
        update_query = """
        UPDATE prices 
        SET avg_price = ? 
        WHERE product_key = ? AND date = ?;
        """
        cursor.execute(update_query, (CORRECT_PRICE, PRODUCT_ID, date_str))
        conn.commit()

        # Verification
        cursor.execute("SELECT avg_price FROM prices WHERE product_key = ? AND date = ?", (PRODUCT_ID, date_str))
        new_result = cursor.fetchone()

        if new_result and new_result[0] == CORRECT_PRICE:
            print(f"\n更新成功！新价格是: {new_result[0]}")
        else:
            print("\n错误: 更新失败或验证失败。")

        conn.close()

    except Exception as e:
        print(f"更新数据库时出错: {e}")

if __name__ == "__main__":
    update_price()
