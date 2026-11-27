"""Đợt đo 3 (case duy nhất của 2.2): SmallBank chuẩn + một phiên báo cáo chạy song song.

- 10.000 tài khoản; 15 phiên giao dịch theo tỉ lệ chuẩn của SmallBank trong BenchBase
  (Amalgamate 15, Balance 15, DepositChecking 15, SendPayment 25, TransactSavings 15, WriteCheck 15);
  25% lượt chọn rơi vào 100 tài khoản nóng (hằng số gốc HOTSPOT_PERCENTAGE / HOTSPOT_FIXED_SIZE của
  SmallBank, rải khắp bảng theo smallbank_mo_rong.patch).
- 1 phiên báo cáo chạy liên tục transaction Report (tổng số dư của N khách liên tiếp).
- Núm vặn: báo cáo phủ 0 (không có phiên báo cáo), 1, 10, 25, 50, 100% số khách.
- PG/MySQL x Repeatable Read/Serializable; làm nóng 3 s, đo <giây> s, chạy lại tối đa 50 lần.
Thứ tự (mức phủ) và cấu hình xoay vòng theo lần lặp. Kết quả nối vào ra/<đợt>/ket_qua.jsonl,
chạy lại lệnh sẽ bỏ qua lượt đã có.

Dùng: python quet_smallbank_3.py <đợt> <số lần> [giây] [--phu 0,10,100]
"""
import argparse
import json
import sys
import time
import traceback
from pathlib import Path

import chay_smallbank as cs
from quet_smallbank import giu_may_thuc, xoay

SF = "0.01"
SO_KHACH = 10000
PHU = [0, 1, 10, 25, 50, 100]
CAU_HINH = [("pg", "REPEATABLE_READ"), ("pg", "SERIALIZABLE"), ("my", "REPEATABLE_READ"), ("my", "SERIALIZABLE")]


def main():
    giu_may_thuc()
    p = argparse.ArgumentParser()
    p.add_argument("dot")
    p.add_argument("so_lan", type=int)
    p.add_argument("giay", type=int, nargs="?", default=15)
    p.add_argument("--phu")
    a = p.parse_args()
    phu = [int(x) for x in a.phu.split(",")] if a.phu else PHU
    goc = Path(__file__).resolve().parent / "ra" / a.dot
    goc.mkdir(parents=True, exist_ok=True)
    f_kq = goc / "ket_qua.jsonl"
    da_co = set()
    if f_kq.exists():
        for d in map(json.loads, f_kq.read_text(encoding="utf8").splitlines()):
            da_co.add((d["phu"], d["he"], d["muc"], d["lan"]))
    can = [(x, he, muc, lan) for lan in range(a.so_lan) for x in phu for he, muc in CAU_HINH]
    if all(k in da_co for k in can):
        print("đã đủ")
        return
    tong, xong, chay_moi, t_bd = len(can), 0, 0, time.time()
    for lan in range(a.so_lan):
        for i, x in enumerate(xoay(phu, lan * 2)):
            for he, muc in xoay(CAU_HINH, lan + i):
                xong += 1
                if (x, he, muc, lan) in da_co:
                    continue
                ra = goc / str(x) / f"{he}_{muc}_{lan}"
                try:
                    kq = cs.chay_doi(he, muc, SF, 15, 1 if x else 0, a.giay, SO_KHACH * x // 100, ra)
                except BaseException:
                    traceback.print_exc()
                    print(f"DỪNG ở phủ {x}% {he} {muc} lần {lan}; chạy lại lệnh để làm tiếp", flush=True)
                    sys.exit(1)
                kq.update(phu=x, lan=lan, luc=time.strftime("%H:%M:%S"))
                with open(f_kq, "a", encoding="utf8") as h:
                    h.write(json.dumps(kq, ensure_ascii=False) + "\n")
                chay_moi += 1
                g = kq["giao_dich"]
                c = sum(g["trang_thai"].get("completed", {}).values())
                rj = sum(g["trang_thai"].get("rejected", {}).values())
                b = kq.get("bao_cao")
                bc = (f" | báo cáo {b['so_tx'] / a.giay:5.1f}/s p95 {b['tre_ms']['sao_ke']['p95']} ms chạy lại "
                      f"{sum(b['trang_thai'].get('rejected', {}).values())}") if b else ""
                con = (time.time() - t_bd) / chay_moi * (tong - xong) / 60
                print(f"[{xong}/{tong}] phủ {x:>3}% {he} {muc:<15} lần {lan}: giao dịch {g['so_tx'] / a.giay:6.0f}"
                      f" tx/s chạy lại {1000 * rj / max(c, 1):5.1f}/1000 p95 ghi {g['tre_ms']['ghi']['p95']} ms"
                      f"{bc} | {kq['may_chu']} {kq.get('ly_do_huy_pg', {}).get('ssi', '')}"
                      f"  (còn ~{con:.0f} phút)", flush=True)


if __name__ == "__main__":
    main()
