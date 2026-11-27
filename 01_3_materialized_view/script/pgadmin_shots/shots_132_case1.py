"""Chụp ảnh pgAdmin cho mục 1.3.2 (làm mới toàn bộ vs cập nhật tăng dần bằng pg_ivm)."""
import re

import psycopg2

from pga_shots import *

SETUP = open("../1_3_2_cap_nhat_mv/03_ivm_setup.sql").read()
IMMV_SQL = re.search(r"(SELECT pgivm\.create_immv\('immv_dt', \$\$.*?\$\$\);)", SETUP, re.S).group(1)

admin = psycopg2.connect(host="127.0.0.1", user="postgres", password="pg", dbname="mvlab")
admin.autocommit = True
ac = admin.cursor()


def reset(with_immv):
    ac.execute("DROP TABLE IF EXISTS immv_dt")
    ac.execute("DELETE FROM order_items WHERE order_id > 2000000")
    ac.execute("DELETE FROM orders WHERE order_id > 2000000")
    ac.execute("VACUUM ANALYZE orders")
    ac.execute("VACUUM ANALYZE order_items")
    ac.execute("REFRESH MATERIALIZED VIEW mv_dt")
    if with_immv:
        ac.execute(IMMV_SQL)
        ac.execute("ANALYZE immv_dt")
    ac.execute("CHECKPOINT")


def tab_in(fr, title):
    fr.locator(f"[role=tab]:text-is('{title}')").first.click()
    fr.page.wait_for_timeout(1000)


WHERE = ("thang = date_trunc('month', now())::date AND danh_muc = 'Laptop' "
         "AND tinh_thanh = 'Hà Nội'")
DEMO_INSERT = f"""-- Case 1: một đơn hàng mới (3 laptop, khách ở Hà Nội)
INSERT INTO orders VALUES (nextval('new_order_seq'),
  (SELECT customer_id FROM customers WHERE city = 'Hà Nội' ORDER BY customer_id LIMIT 1),
  now()::timestamp, 'completed');
INSERT INTO order_items (order_id, line_no, product_id, quantity, unit_price)
SELECT currval('new_order_seq'), 1, product_id, 3, unit_price FROM products WHERE product_id = 1;

-- Doanh thu Laptop ở Hà Nội tháng này, đọc từ 3 đối tượng
SELECT 'v_dt (View)' AS doi_tuong, (SELECT doanh_thu FROM v_dt WHERE {WHERE}) AS doanh_thu
UNION ALL
SELECT 'immv_dt (IMMV, tăng dần)', (SELECT doanh_thu FROM immv_dt WHERE {WHERE})
UNION ALL
SELECT 'mv_dt (MV, chưa REFRESH)', (SELECT doanh_thu FROM mv_dt WHERE {WHERE});"""

DEMO_REFRESH = f"""-- Chiến lược A: làm mới toàn bộ để MV bắt kịp
REFRESH MATERIALIZED VIEW mv_dt;

SELECT 'mv_dt (MV, sau REFRESH)' AS doi_tuong,
       (SELECT doanh_thu FROM mv_dt WHERE {WHERE}) AS doanh_thu;"""

LOAD_B = """-- Case 2, chiến lược B: đang có IMMV
-- Nạp 20.000 đơn hàng, mỗi đơn một cặp lệnh INSERT (k = 1)
CALL nap_theo_lo(1);"""

LOAD_A = """-- Case 2, chiến lược A: không có IMMV
-- Nạp 20.000 đơn hàng như trên, xong làm mới MV một lần
CALL nap_theo_lo(1);
REFRESH MATERIALIZED VIEW mv_dt;"""

RIGHT = {"x": 352, "y": 30, "width": 1248, "height": 870}


def scroll_home(page, fr):
    fr.locator(".cm-content").first.click()
    page.keyboard.press("Control+Home")
    page.wait_for_timeout(600)


TREE = {"x": 0, "y": 0, "width": 352, "height": 900}

with sync_playwright() as p:
    reset(with_immv=True)
    b, page = open_browser(p)
    connect_db(page)
    expand_until(page, "Schemas", "public")
    expand_until(page, "public", "Tables")
    expand_until(page, "Tables", "orders")
    expand_until(page, "orders", "Triggers")
    for _ in range(4):
        if any(n.startswith("IVM_trigger") for n in names(page)):
            break
        node(page, "Triggers").locator("i.directory-toggle").click()
        page.wait_for_timeout(3000)
    # cuộn cây để thấy bảng orders và các trigger
    node(page, "orders").scroll_into_view_if_needed()
    page.mouse.move(150, 500)
    page.mouse.wheel(0, 300)
    page.wait_for_timeout(800)
    node(page, "immv_dt").click()
    page.wait_for_timeout(800)
    print([n for n in names(page) if n.startswith("IVM")])
    shot(page, "132_tree_ivm", clip=TREE)

    fr = open_query_tool(page)
    set_sql(page, fr, DEMO_INSERT)
    execute(page, fr)
    scroll_home(page, fr)
    shot(page, "132_case1_fresh", clip=RIGHT)
    set_sql(page, fr, DEMO_REFRESH)
    execute(page, fr)
    scroll_home(page, fr)
    shot(page, "132_case1_refresh", clip=RIGHT)
    b.close()
    reset(with_immv=False)
print("CASE1_SHOTS_DONE")
