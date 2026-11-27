"""Tự động hóa pgAdmin 4 (9.18) bằng Playwright để chụp ảnh màn hình cho báo cáo.

Dùng: python3 pga_shots.py <kịch_bản>
"""
import os
import sqlite3
import sys
import time

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5050/browser/"
OUT = "shots"
SERVER = "PostgreSQL 16 - MV Lab"


# ---------------------------------------------------------------- khởi động
def reset_state():
    c = sqlite3.connect(os.path.expanduser("~/pgadmin_data/pgadmin4.db"))
    c.execute("DELETE FROM application_state")
    c.execute("DELETE FROM setting WHERE setting IN ('Browser/Layout', 'browser_tree_state')")
    c.commit()
    c.close()


def open_browser(p, width=1600, height=900):
    reset_state()
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome",
                          args=["--no-sandbox", "--no-proxy-server"])
    ctx = b.new_context(viewport={"width": width, "height": height}, device_scale_factor=1.5)
    page = ctx.new_page()
    page.goto(BASE, wait_until="networkidle")
    page.wait_for_selector("text=Servers", timeout=60000)
    page.wait_for_timeout(1500)
    return b, page


def shot(page, name, clip=None):
    path = f"{OUT}/{name}.png"
    page.screenshot(path=path, clip=clip)
    print("saved", path)


# ---------------------------------------------------------------- cây đối tượng
def node(page, text):
    return page.locator(f"div.file-entry:has(span.file-name:text-is('{text}'))").first


def names(page):
    return page.locator("span.file-name").all_inner_texts()


def expand_until(page, parent, child, tries=5):
    for _ in range(tries):
        if child in names(page):
            return
        node(page, parent).locator("i.directory-toggle").click()
        page.wait_for_timeout(2500)
    raise RuntimeError(f"không mở được {parent} -> {child}")


def connect_db(page, db="mvlab"):
    expand_until(page, "Servers", SERVER)
    expand_until(page, SERVER, "Databases")
    expand_until(page, "Databases", db)
    expand_until(page, db, "Schemas")
    node(page, db).click()
    page.wait_for_timeout(800)


def select_tab(page, title):
    tabs = page.locator("div.dock-tab-btn:visible")
    for i in range(tabs.count()):
        t = tabs.nth(i)
        if t.inner_text().strip() == title:
            box = t.bounding_box()
            if not box or box["y"] < 0 or box["y"] > 900:
                continue
            t.dispatch_event("click")
            page.wait_for_timeout(1500)
            return
    raise RuntimeError(f"không thấy tab {title}")


# ---------------------------------------------------------------- Query Tool
def open_query_tool(page):
    page.locator("text=Tools").first.click()
    page.wait_for_timeout(700)
    page.get_by_role("menuitem").filter(has_text="Query Tool").first.click()
    page.wait_for_timeout(3000)
    fr = qt_frame(page)
    fr.wait_for_selector(".cm-content", timeout=30000)
    page.wait_for_timeout(2500)
    return fr


def qt_frame(page):
    frames = [f for f in page.frames if "sqleditor/panel" in f.url]
    return frames[-1]


def set_sql(page, fr, sql):
    ed = fr.locator(".cm-content").first
    ed.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")
    page.keyboard.insert_text(sql)
    page.wait_for_timeout(400)
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)


def wait_done(fr, timeout=180):
    t0 = time.time()
    fr.page.wait_for_timeout(800)
    while time.time() - t0 < timeout:
        txt = fr.locator("body").inner_text()
        if "Waiting for the query to complete" not in txt and "Query complete" in txt:
            return
        fr.page.wait_for_timeout(500)
    raise TimeoutError("query did not finish")


def execute(page, fr, key="F5"):
    fr.locator(".cm-content").first.click()
    page.keyboard.press(key)
    wait_done(fr)
    page.wait_for_timeout(1500)


def status_text(fr):
    return fr.locator("body").inner_text().split("\n")[-6:]
