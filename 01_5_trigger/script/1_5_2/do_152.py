"""Đo thời gian hai tác vụ cập nhật (bien_the_152.TAC_VU) với ba cách đặt trigger (bien_the_152.CACH)
trên PostgreSQL (container hqtcsdl-pg16, CSDL trglab).

Mỗi lần đo: mở transaction, chạy UPDATE (bấm giờ riêng câu UPDATE, đã gồm thời gian chạy trigger),
đếm số dòng lịch sử được ghi, rồi ROLLBACK và VACUUM để bảng trở lại như cũ. Một lần làm nóng cho mỗi
cặp (tác vụ, cách) rồi đo N lần, thứ tự các cách được xoay vòng qua từng vòng.
Dùng: python do_152.py [N] [file_json]"""
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "1_5_1"))
import ket_noi  # noqa: E402

import bien_the_152 as bt  # noqa: E402

sys.stdout.reconfigure(encoding="utf8", line_buffering=True)
N = int(sys.argv[1]) if len(sys.argv) > 1 else 15
FILE_OUT = sys.argv[2] if len(sys.argv) > 2 else "ket_qua_152.json"


def chay(cur, sql):
    cur.execute("BEGIN")
    t0 = time.perf_counter()
    cur.execute(sql)
    ms = (time.perf_counter() - t0) * 1000
    so_dong = cur.rowcount
    cur.execute("SELECT count(*) FROM lich_su_trang_thai")
    lich_su = cur.fetchone()[0]
    cur.execute("ROLLBACK")
    cur.execute("VACUUM don_hang")
    return ms, so_dong, lich_su


conn = ket_noi.pg()
cur = conn.cursor()
cur.execute("SELECT version()")
phien_ban = cur.fetchone()[0]
print("###", phien_ban)
ten_cach = list(bt.CACH)
kq = {}
for tv, sql in bt.TAC_VU.items():
    for c in ten_cach:  # làm nóng
        cur.execute(bt.CACH[c])
        ms, n, ls = chay(cur, sql)
        print(f"  [nóng] {tv} {c}: {ms:.0f} ms, {n} dòng, lịch sử {ls}")
    for vong in range(N):
        k = vong % len(ten_cach)
        for c in ten_cach[k:] + ten_cach[:k]:
            cur.execute(bt.CACH[c])
            ms, n, ls = chay(cur, sql)
            r = kq.setdefault(tv, {}).setdefault(c, {"ms": [], "so_dong": n, "lich_su": ls})
            r["ms"].append(round(ms, 1))
            print(f"  {tv} vòng {vong + 1} {c}: {ms:.0f} ms, {n} dòng, lịch sử {ls}")
cur.execute(bt.DON)  # gỡ trigger sau khi đo
conn.close()
for tv in kq:
    goc = statistics.median(kq[tv]["khong"]["ms"])
    for c, r in kq[tv].items():
        r["trung_vi"] = round(statistics.median(r["ms"]), 1)
        print(f"=> {tv} {c}: trung vị {r['trung_vi']:.0f} ms (+{(r['trung_vi'] / goc - 1) * 100:.0f}%), "
              f"lịch sử {r['lich_su']}")
json.dump({"N": N, "mo_ta": __doc__, "phien_ban": phien_ban, "ket_qua": kq},
          open(FILE_OUT, "w", encoding="utf8"), ensure_ascii=False, indent=1)
print("DA_LUU", FILE_OUT)
