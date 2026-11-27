"""Chụp tab Explain > Analysis (có thời gian) cho View và MV, panel kết quả được phóng to."""
from pga_shots import *
from q131 import Q2

with sync_playwright() as p:
    b, page = open_browser(p)
    connect_db(page)
    fr = open_query_tool(page)
    set_sql(page, fr, Q2.format(kind="VIEW", src="v_doanh_thu_thang"))
    execute(page, fr)                       # khởi động bộ đệm
    for kind, src, tag in [("VIEW", "v_doanh_thu_thang", "view"),
                           ("MATERIALIZED VIEW", "mv_doanh_thu_thang", "mv")]:
        set_sql(page, fr, Q2.format(kind=kind, src=src))
        fr.locator(".cm-content").first.click()
        page.keyboard.press("Shift+F7")
        wait_done(fr)
        page.wait_for_timeout(2000)
        fr.locator("[role=tab]:text-is('Analysis')").first.click()
        page.wait_for_timeout(1000)
        fr.locator("[aria-label='Maximise']").last.click()
        page.wait_for_timeout(1500)
        shot(page, f"131_analysis_{tag}", clip={"x": 352, "y": 64, "width": 1248, "height": 836})
        btn = fr.locator("[aria-label='Restore']")
        if btn.count():
            btn.last.click()
        else:
            fr.locator("[aria-label='Maximise']").last.click()
        page.wait_for_timeout(1000)
    b.close()
