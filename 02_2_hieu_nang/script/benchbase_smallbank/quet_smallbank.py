"""Đợt đo SmallBank: đổi tỉ lệ đọc và độ nóng, so Serializable với Repeatable Read trong từng hệ.

Yếu tố:
- tỉ lệ transaction chỉ đọc (Balance): 100, 90, 75, 50, 25, 0%; phần ghi chia đều cho 5 loại ghi
  (Amalgamate, DepositChecking, SendPayment, TransactSavings, WriteCheck);
- độ nóng: 10.000 tài khoản (scalefactor 0,01, phân tán) và 100 tài khoản (0,0001, nóng);
- hệ x mức: PostgreSQL và MySQL, mỗi hệ ở Repeatable Read và Serializable.
Cố định: 8 tiến trình, không giới hạn tốc độ, làm nóng 3 s, đo 15 s, chạy lại tối đa 50 lần.
Mỗi lượt khôi phục số dư từ bản gốc. Thứ tự tỉ lệ và cấu hình xoay vòng theo lần lặp để tránh lệch
theo thời gian. Kết quả nối vào ra/<đợt>/ket_qua.jsonl; chạy lại lệnh sẽ bỏ qua lượt đã có.

Dùng: python quet_smallbank.py <đợt> <số lần> [giây] [--chi-he pg|my] [--ti-le 100,50] [--nong nong]
"""
import argparse
import json
import sys
import time
import traceback
from pathlib import Path

import chay_smallbank as cs

NONG = {"phan_tan": "0.01", "nong": "0.0001"}
TI_LE = [100, 90, 75, 50, 25, 0]
CAU_HINH = [("pg", "REPEATABLE_READ"), ("pg", "SERIALIZABLE"), ("my", "REPEATABLE_READ"), ("my", "SERIALIZABLE")]


def weights(r):
    w = (100 - r) // 5
    return f"{w},{r},{w},{w},{w},{w}"


def xoay(x, k):
    k %= len(x)
    return x[k:] + x[:k]


def giu_may_thuc():
    """Đêm 25/11 máy ngủ lúc 23:52 giữa một lượt đo (lượt đó đo ra 24.436 giây). Trên Windows, báo hệ điều
    hành không ngủ khi rảnh chừng nào tiến trình này còn chạy (không đổi cài đặt; gập máy vẫn ngủ)."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)


def main():
    giu_may_thuc()
    p = argparse.ArgumentParser()
    p.add_argument("dot")
    p.add_argument("so_lan", type=int)
    p.add_argument("giay", type=int, nargs="?", default=15)
    p.add_argument("--chi-he")
    p.add_argument("--ti-le")
    p.add_argument("--nong")
    a = p.parse_args()
    ti_le = [int(x) for x in a.ti_le.split(",")] if a.ti_le else TI_LE
    cau_hinh = [c for c in CAU_HINH if not a.chi_he or c[0] == a.chi_he]
    nong = {k: v for k, v in NONG.items() if not a.nong or k in a.nong.split(",")}
    goc = Path(__file__).resolve().parent / "ra" / a.dot
    goc.mkdir(parents=True, exist_ok=True)
    f_kq = goc / "ket_qua.jsonl"
    da_co = set()
    if f_kq.exists():
        for d in map(json.loads, f_kq.read_text(encoding="utf8").splitlines()):
            da_co.add((d["nhan"], d["ti_le_doc"], d["he"], d["muc"], d["lan"]))
    tong = len(nong) * a.so_lan * len(ti_le) * len(cau_hinh)
    xong = 0
    t_bd = time.time()
    for nhan, sf in nong.items():
        can = [(nhan, r, he, muc, lan) for lan in range(a.so_lan) for r in ti_le for he, muc in cau_hinh]
        if all(k in da_co for k in can):
            xong += len(can)
            continue
        for he in sorted({c[0] for c in cau_hinh}):
            cs.nap(he, sf)
        for lan in range(a.so_lan):
            for i, r in enumerate(xoay(ti_le, lan)):
                for he, muc in xoay(cau_hinh, lan + i):
                    xong += 1
                    if (nhan, r, he, muc, lan) in da_co:
                        continue
                    ra = goc / nhan / str(r) / f"{he}_{muc}_{lan}"
                    try:
                        kq = cs.chay(he, muc, sf, 8, a.giay, weights(r), ra)
                    except BaseException:
                        traceback.print_exc()
                        print(f"DỪNG ở {nhan} {r}% {he} {muc} lần {lan}; chạy lại lệnh để làm tiếp", flush=True)
                        sys.exit(1)
                    kq.update(nhan=nhan, ti_le_doc=r, lan=lan, luc=time.strftime("%H:%M:%S"))
                    with open(f_kq, "a", encoding="utf8") as h:
                        h.write(json.dumps(kq, ensure_ascii=False) + "\n")
                    tt = kq["trang_thai"]
                    c = sum(tt.get("completed", {}).values())
                    rj = sum(tt.get("rejected", {}).values())
                    con = (time.time() - t_bd) / xong * (tong - xong) / 60
                    print(f"[{xong}/{tong}] {nhan} {r:>3}% {he} {muc:<15} lần {lan}: {kq['so_tx'] / a.giay:7.0f} tx/s,"
                          f" chạy lại {1000 * rj / max(c, 1):6.1f}/1000, p95 {kq['tre_ms']['tat_ca']['p95']} ms,"
                          f" máy chủ {kq['may_chu']}  (còn ~{con:.0f} phút)", flush=True)


if __name__ == "__main__":
    main()
