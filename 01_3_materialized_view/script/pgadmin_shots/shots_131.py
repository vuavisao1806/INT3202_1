"""Chụp ảnh pgAdmin cho mục 1.3.1 (View vs Materialized View)."""
from pga_shots import *


def select_tab_in(fr, title):
    fr.locator(f"[role=tab]:text-is('{title}')").first.click()
    fr.page.wait_for_timeout(1200)

Q2 = """-- Top 5 danh mục có doanh thu cao nhất năm 2025 (đọc qua {kind})
SELECT danh_muc, sum(doanh_thu) AS doanh_thu_2025
FROM {src}
WHERE thang >= DATE '2025-01-01'
GROUP BY danh_muc
ORDER BY doanh_thu_2025 DESC
LIMIT 5;"""

with sync_playwright() as p:
    b, page = open_browser(p)
    connect_db(page)

    # 1) Cây đối tượng: View và Materialized View, tab SQL của MV
    expand_until(page, "Schemas", "public")
    expand_until(page, "public", "Materialized Views")
    expand_until(page, "Views", "v_doanh_thu_thang")
    expand_until(page, "Materialized Views", "mv_doanh_thu_thang")
    node(page, "mv_doanh_thu_thang").click()
    page.wait_for_timeout(1000)
    select_tab(page, "SQL")
    shot(page, "131_tree_mv_sql")

    # 2) Query Tool: cùng một truy vấn qua View và qua MV
    fr = open_query_tool(page)
    RIGHT = {"x": 352, "y": 30, "width": 1248, "height": 870}
    # chạy khởi động một lần để dữ liệu nằm trong bộ đệm (giống điều kiện benchmark)
    set_sql(page, fr, Q2.format(kind="VIEW", src="v_doanh_thu_thang"))
    execute(page, fr)
    for kind, src in [("VIEW", "v_doanh_thu_thang"), ("MATERIALIZED VIEW", "mv_doanh_thu_thang")]:
        set_sql(page, fr, Q2.format(kind=kind, src=src))
        execute(page, fr)
        print(kind, status_text(fr))
        shot(page, f"131_q2_{'view' if kind == 'VIEW' else 'mv'}", clip=RIGHT)

    # 3) EXPLAIN ANALYZE dạng đồ họa
    for kind, src in [("VIEW", "v_doanh_thu_thang"), ("MATERIALIZED VIEW", "mv_doanh_thu_thang")]:
        set_sql(page, fr, Q2.format(kind=kind, src=src))
        fr.locator(".cm-content").first.click()
        page.keyboard.press("Shift+F7")
        wait_done(fr)
        page.wait_for_timeout(2500)
        shot(page, f"131_explain_{'view' if kind == 'VIEW' else 'mv'}", clip=RIGHT)
        select_tab_in(fr, "Analysis")
        shot(page, f"131_analysis_{'view' if kind == 'VIEW' else 'mv'}", clip=RIGHT)
        select_tab_in(fr, "Graphical")
    b.close()
