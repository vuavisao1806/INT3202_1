"""Kiểm tra các khác biệt về tính năng trigger giữa PostgreSQL 16 và MySQL 26.7 trên CSDL nhỏ trgkt:
  S1-S3  nhật ký 4 bảng (05_nhat_ky_pg.sql / 05_nhat_ky_mysql.sql): số đối tượng, số dòng lệnh,
         ghi đúng 12 thao tác, và thêm cột mới thì nhật ký có tự có cột đó không
  S4     trigger trên view (INSTEAD OF) để "xóa mềm" đơn hàng qua view
  S5     xóa đơn hàng kéo theo xóa dòng hàng (ON DELETE CASCADE): trigger trên order_items có chạy không
  S6     các cú pháp PostgreSQL có mà MySQL không có
Dùng: python 04_kiem_tra_tinh_nang.py  (ghi ket_qua_tinh_nang.json)"""
import json
import re
import sys

import ket_noi

sys.stdout.reconfigure(encoding="utf8", line_buffering=True)
KQ = {"pg": {}, "my": {}}

SCHEMA_PG = """
CREATE TABLE customers (customer_id int PRIMARY KEY, full_name text, city text, segment text,
                        created_at timestamp);
CREATE TABLE products (product_id int PRIMARY KEY, product_name text, category text, unit_price numeric(12,0));
CREATE TABLE orders (order_id bigint PRIMARY KEY, customer_id int REFERENCES customers,
                     order_date timestamp, status text);
CREATE TABLE order_items (order_id bigint REFERENCES orders ON DELETE CASCADE, line_no int,
                          product_id int REFERENCES products, quantity int, unit_price numeric(12,0),
                          PRIMARY KEY (order_id, line_no));
"""
SCHEMA_MY = [
    "CREATE TABLE customers (customer_id int PRIMARY KEY, full_name varchar(100), city varchar(50), "
    "segment varchar(20), created_at datetime(6))",
    "CREATE TABLE products (product_id int PRIMARY KEY, product_name varchar(100), category varchar(50), "
    "unit_price decimal(12,0))",
    "CREATE TABLE orders (order_id bigint PRIMARY KEY, customer_id int, order_date datetime(6), "
    "status varchar(20), FOREIGN KEY (customer_id) REFERENCES customers (customer_id))",
    "CREATE TABLE order_items (order_id bigint, line_no int, product_id int, quantity int, "
    "unit_price decimal(12,0), PRIMARY KEY (order_id, line_no), "
    "FOREIGN KEY (order_id) REFERENCES orders (order_id) ON DELETE CASCADE, "
    "FOREIGN KEY (product_id) REFERENCES products (product_id))",
]
SEED = [
    "INSERT INTO customers VALUES (1, 'Nguyen Van A', 'Ha Noi', 'retail', '2025-01-01'), "
    "(2, 'Tran Thi B', 'Da Nang', 'retail', '2025-01-02')",
    "INSERT INTO products VALUES (1, 'Ao', 'Thoi trang', 200000), (2, 'Sach', 'Sach', 90000)",
    "INSERT INTO orders VALUES (1, 1, '2025-06-01', 'completed'), (2, 2, '2025-06-02', 'completed')",
    "INSERT INTO order_items VALUES (1, 1, 1, 1, 200000), (1, 2, 2, 2, 90000), (1, 3, 2, 1, 90000), "
    "(2, 1, 1, 1, 200000)",
]
# Mỗi bảng: 1 INSERT, 1 UPDATE, 1 DELETE -> nhật ký phải có đúng 12 dòng
THAO_TAC = [
    "INSERT INTO customers VALUES (3, 'Le Van C', 'Hue', 'vip', '2025-01-03')",
    "UPDATE customers SET segment = 'retail' WHERE customer_id = 3",
    "DELETE FROM customers WHERE customer_id = 3",
    "INSERT INTO products VALUES (3, 'But', 'Van phong pham', 5000)",
    "UPDATE products SET unit_price = 6000 WHERE product_id = 3",
    "DELETE FROM products WHERE product_id = 3",
    "INSERT INTO orders VALUES (3, 1, '2025-06-03', 'completed')",
    "UPDATE orders SET status = 'returned' WHERE order_id = 3",
    "DELETE FROM orders WHERE order_id = 3",
    "INSERT INTO order_items VALUES (2, 2, 2, 1, 90000)",
    "UPDATE order_items SET quantity = 3 WHERE order_id = 2 AND line_no = 2",
    "DELETE FROM order_items WHERE order_id = 2 AND line_no = 2",
]
VIEW = ("CREATE VIEW v_don_hang AS SELECT o.order_id, o.status, c.full_name, c.city "
        "FROM orders o JOIN customers c ON c.customer_id = o.customer_id")


def dong_lenh(path):
    """Số dòng lệnh (bỏ dòng trống và dòng chú thích) và số đối tượng được tạo trong một file SQL."""
    s = open(path, encoding="utf8").read()
    dong = [d for d in s.splitlines() if d.strip() and not d.strip().startswith("--")]
    return {"so_dong": len(dong),
            "so_trigger": len(re.findall(r"CREATE TRIGGER", s)),
            "so_ham": len(re.findall(r"CREATE FUNCTION", s))}


def loi(cur, sql):
    try:
        cur.execute(sql)
        return "OK"
    except Exception as e:  # noqa: BLE001  (ghi lại thông báo lỗi để đưa vào báo cáo)
        return f"LỖI: {str(e).splitlines()[0][:160]}"


# ======================= PostgreSQL =======================
c = ket_noi.pg("postgres")
c.cursor().execute("DROP DATABASE IF EXISTS trgkt")
c.cursor().execute("CREATE DATABASE trgkt")
c.close()
c = ket_noi.pg("trgkt")
cur = c.cursor()
cur.execute(SCHEMA_PG)
for s in SEED:
    cur.execute(s)
cur.execute(open("05_nhat_ky_pg.sql", encoding="utf8").read())
KQ["pg"]["S1_file"] = dong_lenh("05_nhat_ky_pg.sql")
for s in THAO_TAC:
    cur.execute(s)
cur.execute("SELECT bang, thao_tac, count(*) FROM nhat_ky GROUP BY 1, 2 ORDER BY 1, 2")
KQ["pg"]["S2_nhat_ky"] = [list(r) for r in cur.fetchall()]
cur.execute("ALTER TABLE customers ADD COLUMN phone text")
cur.execute("UPDATE customers SET phone = '0900000001' WHERE customer_id = 1")
cur.execute("SELECT du_lieu_moi ? 'phone' FROM nhat_ky ORDER BY id DESC LIMIT 1")
KQ["pg"]["S3_cot_moi_co_trong_nhat_ky"] = cur.fetchone()[0]

# S4: xóa qua view nối hai bảng -> thực chất đổi trạng thái thành cancelled
cur.execute(VIEW)
cur.execute("BEGIN")
KQ["pg"]["S4_xoa_qua_view_khi_chua_co_trigger"] = loi(cur, "DELETE FROM v_don_hang WHERE order_id = 2")
cur.execute("ROLLBACK")
cur.execute("""
CREATE FUNCTION xoa_mem_don_hang() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE orders SET status = 'cancelled' WHERE order_id = OLD.order_id;
  RETURN OLD;
END $$;
CREATE TRIGGER trg_xoa_mem INSTEAD OF DELETE ON v_don_hang
  FOR EACH ROW EXECUTE FUNCTION xoa_mem_don_hang();""")
KQ["pg"]["S4_xoa_qua_view_co_instead_of"] = loi(cur, "DELETE FROM v_don_hang WHERE order_id = 2")
cur.execute("SELECT status FROM orders WHERE order_id = 2")
KQ["pg"]["S4_trang_thai_don_2_sau_khi_xoa"] = cur.fetchone()[0]

# S5: xóa đơn 1 kéo theo 3 dòng hàng
cur.execute("SELECT count(*) FROM nhat_ky WHERE bang = 'order_items' AND thao_tac = 'DELETE'")
truoc = cur.fetchone()[0]
cur.execute("DELETE FROM orders WHERE order_id = 1")
cur.execute("SELECT count(*) FROM nhat_ky WHERE bang = 'order_items' AND thao_tac = 'DELETE'")
KQ["pg"]["S5_dong_hang_bi_xoa_theo_duoc_ghi"] = cur.fetchone()[0] - truoc

# S6: các cú pháp chỉ PostgreSQL có (tạo thử rồi xóa)
cur.execute("CREATE FUNCTION f_rong() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NULL; END $$")
CU_PHAP = {
    "nhieu_su_kien": "CREATE TRIGGER t1 AFTER INSERT OR UPDATE ON orders FOR EACH ROW EXECUTE FUNCTION f_rong()",
    "muc_cau_lenh": "CREATE TRIGGER t2 AFTER UPDATE ON orders FOR EACH STATEMENT EXECUTE FUNCTION f_rong()",
    "update_of_cot": "CREATE TRIGGER t3 AFTER UPDATE OF status ON orders FOR EACH ROW EXECUTE FUNCTION f_rong()",
    "dieu_kien_when": "CREATE TRIGGER t4 AFTER UPDATE ON orders FOR EACH ROW "
                      "WHEN (NEW.status IS DISTINCT FROM OLD.status) EXECUTE FUNCTION f_rong()",
    "truncate": "CREATE TRIGGER t5 AFTER TRUNCATE ON orders FOR EACH STATEMENT EXECUTE FUNCTION f_rong()",
    "or_replace": "CREATE OR REPLACE TRIGGER t1 AFTER INSERT ON orders FOR EACH ROW EXECUTE FUNCTION f_rong()",
}
KQ["pg"]["S6"] = {k: loi(cur, v) for k, v in CU_PHAP.items()}
c.close()

# ======================= MySQL =======================
m = ket_noi.mysql(None)
cur = m.cursor()
cur.execute("DROP DATABASE IF EXISTS trgkt")
cur.execute("CREATE DATABASE trgkt")
cur.execute("USE trgkt")
for s in SCHEMA_MY + SEED:
    cur.execute(s)
sql_my = open("05_nhat_ky_mysql.sql", encoding="utf8").read()
sql_my = "\n".join(d for d in sql_my.splitlines() if not d.strip().startswith("--"))
for s in re.split(r";\s*\n", sql_my):
    if s.strip():
        cur.execute(s)
KQ["my"]["S1_file"] = dong_lenh("05_nhat_ky_mysql.sql")
for s in THAO_TAC:
    cur.execute(s)
cur.execute("SELECT bang, thao_tac, count(*) FROM nhat_ky GROUP BY 1, 2 ORDER BY 1, 2")
KQ["my"]["S2_nhat_ky"] = [list(r) for r in cur.fetchall()]
cur.execute("ALTER TABLE customers ADD COLUMN phone varchar(20)")
cur.execute("UPDATE customers SET phone = '0900000001' WHERE customer_id = 1")
cur.execute("SELECT JSON_CONTAINS_PATH(du_lieu_moi, 'one', '$.phone') FROM nhat_ky ORDER BY id DESC LIMIT 1")
KQ["my"]["S3_cot_moi_co_trong_nhat_ky"] = bool(cur.fetchone()[0])

cur.execute(VIEW)
KQ["my"]["S4_xoa_qua_view_khi_chua_co_trigger"] = loi(cur, "DELETE FROM v_don_hang WHERE order_id = 2")
KQ["my"]["S4_tao_trigger_tren_view"] = loi(
    cur, "CREATE TRIGGER trg_xoa_mem BEFORE DELETE ON v_don_hang FOR EACH ROW "
         "UPDATE orders SET status = 'cancelled' WHERE order_id = OLD.order_id")

cur.execute("SHOW VARIABLES LIKE 'innodb_native_foreign_keys'")
KQ["my"]["innodb_native_foreign_keys"] = cur.fetchone()[1]
cur.execute("SELECT count(*) FROM nhat_ky WHERE bang = 'order_items' AND thao_tac = 'DELETE'")
truoc = cur.fetchone()[0]
cur.execute("DELETE FROM orders WHERE order_id = 1")  # mặc định: enable_cascade_triggers = OFF
cur.execute("SELECT count(*) FROM order_items WHERE order_id = 1")
KQ["my"]["S5_dong_hang_con_lai_cua_don_1"] = cur.fetchone()[0]
cur.execute("SELECT count(*) FROM nhat_ky WHERE bang = 'order_items' AND thao_tac = 'DELETE'")
sau = cur.fetchone()[0]
KQ["my"]["S5_dong_hang_bi_xoa_theo_duoc_ghi_mac_dinh"] = sau - truoc
cur.execute("SET SESSION enable_cascade_triggers = ON")
cur.execute("DELETE FROM orders WHERE order_id = 2")
cur.execute("SELECT count(*) FROM nhat_ky WHERE bang = 'order_items' AND thao_tac = 'DELETE'")
KQ["my"]["S5_dong_hang_bi_xoa_theo_duoc_ghi_khi_bat_enable_cascade_triggers"] = cur.fetchone()[0] - sau

CU_PHAP_MY = {
    "nhieu_su_kien": "CREATE TRIGGER t1 AFTER INSERT OR UPDATE ON orders FOR EACH ROW SET @x = 1",
    "muc_cau_lenh": "CREATE TRIGGER t2 AFTER UPDATE ON orders FOR EACH STATEMENT SET @x = 1",
    "update_of_cot": "CREATE TRIGGER t3 AFTER UPDATE OF status ON orders FOR EACH ROW SET @x = 1",
    "dieu_kien_when": "CREATE TRIGGER t4 AFTER UPDATE ON orders FOR EACH ROW "
                      "WHEN (NEW.status <> OLD.status) SET @x = 1",
    "truncate": "CREATE TRIGGER t5 AFTER TRUNCATE ON orders FOR EACH ROW SET @x = 1",
    "or_replace": "CREATE OR REPLACE TRIGGER t1 AFTER INSERT ON orders FOR EACH ROW SET @x = 1",
}
KQ["my"]["S6"] = {k: loi(cur, v) for k, v in CU_PHAP_MY.items()}
cur.execute("SELECT VERSION()")
KQ["my"]["phien_ban"] = cur.fetchone()[0]
m.close()

c = ket_noi.pg("trgkt")
cur = c.cursor()
cur.execute("SELECT version()")
KQ["pg"]["phien_ban"] = cur.fetchone()[0]
c.close()

print(json.dumps(KQ, ensure_ascii=False, indent=1))
json.dump(KQ, open("ket_qua_tinh_nang.json", "w", encoding="utf8"), ensure_ascii=False, indent=1)
print("DA_LUU ket_qua_tinh_nang.json")
