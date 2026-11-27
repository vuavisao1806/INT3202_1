"""Núm thứ hai của case 2: ghi dồn vào ít dòng nóng (không có phiên báo cáo).

15 phiên giao dịch theo tỉ lệ chuẩn của SmallBank, 10.000 khách. Mỗi mức là (tỉ lệ lượt chọn rơi vào
tài khoản nóng, số tài khoản nóng, cách đặt): "rai" = rải khắp bảng, "sat" = mã 0..N-1 nằm cạnh nhau
(như dữ liệu mới nhất, cùng một trang dữ liệu và trang chỉ mục). PG/MySQL x RR/SER.
Kết quả nối vào ra/<đợt>/ket_qua.jsonl, chạy lại lệnh sẽ bỏ qua lượt đã có.

Dùng: python quet_nong_ghi.py <đợt> <số lần> [giây] [--muc 90-10-rai,90-1-rai]
"""
import argparse
import json
import sys
import time
import traceback
from pathlib import Path

import chay_smallbank as cs
from quet_smallbank import giu_may_thuc, xoay

MUC = ["25-100-rai", "90-100-rai", "90-10-rai", "90-1-rai", "90-100-sat", "90-10-sat"]
CAU_HINH = [("pg", "REPEATABLE_READ"), ("pg", "SERIALIZABLE"), ("my", "REPEATABLE_READ"), ("my", "SERIALIZABLE")]


def main():
    giu_may_thuc()
    p = argparse.ArgumentParser()
    p.add_argument("dot")
    p.add_argument("so_lan", type=int)
    p.add_argument("giay", type=int, nargs="?", default=15)
    p.add_argument("--muc")
    a = p.parse_args()
    muc_ds = a.muc.split(",") if a.muc else MUC
    goc = Path(__file__).resolve().parent / "ra" / a.dot
    goc.mkdir(parents=True, exist_ok=True)
    f_kq = goc / "ket_qua.jsonl"
    da_co = set()
    if f_kq.exists():
        for d in map(json.loads, f_kq.read_text(encoding="utf8").splitlines()):
            da_co.add((d["nong"], d["he"], d["muc"], d["lan"]))
    can = [(m, he, muc, lan) for lan in range(a.so_lan) for m in muc_ds for he, muc in CAU_HINH]
    tong, xong, chay_moi, t_bd = len(can), 0, 0, time.time()
    for lan in range(a.so_lan):
        for i, m in enumerate(xoay(muc_ds, lan * 2)):
            pct, n, cach = m.split("-")
            for he, muc in xoay(CAU_HINH, lan + i):
                xong += 1
                if (m, he, muc, lan) in da_co:
                    continue
                ra = goc / m / f"{he}_{muc}_{lan}"
                try:
                    kq = cs.chay_doi(he, muc, "0.01", 15, 0, a.giay, 0, ra, hotspot_pct=int(pct),
                                     hotspot_size=int(n), hotspot_sat=cach == "sat")
                except BaseException:
                    traceback.print_exc()
                    print(f"DỪNG ở {m} {he} {muc} lần {lan}; chạy lại lệnh để làm tiếp", flush=True)
                    sys.exit(1)
                kq.update(nong=m, lan=lan, luc=time.strftime("%H:%M:%S"))
                with open(f_kq, "a", encoding="utf8") as h:
                    h.write(json.dumps(kq, ensure_ascii=False) + "\n")
                chay_moi += 1
                g = kq["giao_dich"]
                tt = g["trang_thai"]
                c = sum(tt.get("completed", {}).values())
                rj = sum(tt.get("rejected", {}).values())
                con = (time.time() - t_bd) / chay_moi * (tong - xong) / 60
                print(f"[{xong}/{tong}] {m:<11} {he} {muc:<15} lần {lan}: {g['so_tx'] / a.giay:6.0f} tx/s, "
                      f"hủy {100 * rj / max(c + rj, 1):5.2f}%, chặn {kq.get('phien_cho_khoa_tb')}, "
                      f"p95 ghi {g['tre_ms']['ghi']['p95']} ms, {kq['may_chu']} {kq.get('ly_do_huy_pg', '')}"
                      f"  (còn ~{con:.0f} phút)", flush=True)


if __name__ == "__main__":
    main()
