"""Đo thời gian hai tác vụ cập nhật (bien_the.TAC_VU) với từng cách đặt trigger (bien_the.PG / MY).

Mỗi lần đo: mở transaction, chạy UPDATE (bấm giờ riêng câu UPDATE, đã gồm thời gian chạy trigger),
đếm số dòng nhật ký được ghi, rồi ROLLBACK để dữ liệu trở lại như cũ. Ở PostgreSQL chạy thêm VACUUM
sau mỗi lần để dọn phiên bản dòng cũ. Một lần làm nóng cho mỗi cặp (tác vụ, cách) rồi đo N lần,
thứ tự các cách được xoay vòng qua từng vòng.  Dùng: python 03_do.py [N] [file_json] [pg|my|all]"""
import json
import statistics
import sys
import time

import bien_the
import ket_noi

sys.stdout.reconfigure(encoding="utf8", line_buffering=True)
N = int(sys.argv[1]) if len(sys.argv) > 1 else 7
FILE_OUT = sys.argv[2] if len(sys.argv) > 2 else "ket_qua_do.json"
HE = sys.argv[3] if len(sys.argv) > 3 else "all"


def chay_pg(cur, sql):
    cur.execute("BEGIN")
    t0 = time.perf_counter()
    cur.execute(sql)
    ms = (time.perf_counter() - t0) * 1000
    so_dong = cur.rowcount
    cur.execute("SELECT count(*) FROM lich_su_trang_thai")
    nhat_ky = cur.fetchone()[0]
    cur.execute("ROLLBACK")
    cur.execute("VACUUM don_hang")
    return ms, so_dong, nhat_ky


def chay_my(cur, sql):
    cur.execute("START TRANSACTION")
    t0 = time.perf_counter()
    cur.execute(sql)
    ms = (time.perf_counter() - t0) * 1000
    so_dong = cur.rowcount
    cur.execute("SELECT count(*) FROM lich_su_trang_thai")
    nhat_ky = cur.fetchone()[0]
    cur.execute("ROLLBACK")
    return ms, so_dong, nhat_ky


def cai_pg(cur, sql):
    cur.execute(sql)


def cai_my(cur, cac_lenh):
    for s in cac_lenh:
        cur.execute(s)


def do(ten_he, ket_noi_fn, cac_cach, cai, chay, khoa_sql):
    conn = ket_noi_fn()
    cur = conn.cursor()
    kq = {}
    if ten_he == "pg":
        cur.execute("SELECT version()")
    else:
        cur.execute("SELECT CONCAT('MySQL ', VERSION())")
    phien_ban = cur.fetchone()[0]
    print(f"### {ten_he}: {phien_ban}")
    ten_cach = list(cac_cach)
    for tv, cau in bien_the.TAC_VU.items():
        sql = cau[khoa_sql]
        for c in ten_cach:  # làm nóng
            cai(cur, cac_cach[c])
            ms, n, nk = chay(cur, sql)
            print(f"  [nóng] {tv} {c}: {ms:.0f} ms, {n} dòng, nhật ký {nk}")
        for vong in range(N):
            k = vong % len(ten_cach)
            for c in ten_cach[k:] + ten_cach[:k]:
                cai(cur, cac_cach[c])
                ms, n, nk = chay(cur, sql)
                r = kq.setdefault(tv, {}).setdefault(c, {"ms": [], "so_dong": n, "nhat_ky": nk})
                r["ms"].append(round(ms, 1))
                print(f"  {tv} vòng {vong + 1} {c}: {ms:.0f} ms, {n} dòng, nhật ký {nk}")
    cai(cur, cac_cach[ten_cach[0]])  # gỡ trigger sau khi đo
    conn.close()
    for tv in kq:
        for c, r in kq[tv].items():
            r["trung_vi"] = round(statistics.median(r["ms"]), 1)
            print(f"=> {tv} {c}: trung vị {r['trung_vi']:.0f} ms, nhật ký {r['nhat_ky']}")
    return {"phien_ban": phien_ban, "ket_qua": kq}


out = {"N": N, "mo_ta": __doc__}
if HE in ("pg", "all"):
    out["pg"] = do("pg", ket_noi.pg, bien_the.PG, cai_pg, chay_pg, "pg")
if HE in ("my", "all"):
    out["my"] = do("my", ket_noi.mysql, bien_the.MY, cai_my, chay_my, "my")
json.dump(out, open(FILE_OUT, "w", encoding="utf8"), ensure_ascii=False, indent=1)
print("DA_LUU", FILE_OUT)
