"""Tổng hợp núm "ghi dồn vào ít dòng nóng" (ra/<đợt>/ket_qua.jsonl của quet_nong_ghi.py).
Dùng các đại lượng của tong_hop_3.chi_so; trung vị theo lần lặp; SER/RR ghép cặp trong từng lần.

Dùng: python tong_hop_nong_ghi.py <đợt>
"""
import json
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

from tong_hop_3 import chi_so

sys.stdout.reconfigure(encoding="utf8")
THU_TU = ["25-100-rai", "90-100-rai", "90-10-rai", "90-1-rai", "90-100-sat", "90-10-sat"]


def main():
    dot = sys.argv[1]
    ds = [json.loads(x) for x in (Path(__file__).resolve().parent / "ra" / dot / "ket_qua.jsonl")
          .read_text(encoding="utf8").splitlines()]
    theo = defaultdict(dict)
    for d in ds:
        theo[(d["nong"], d["he"], d["lan"])][d["muc"]] = chi_so(d)
    o = defaultdict(lambda: defaultdict(list))
    for (m, he, _), x in theo.items():
        for muc, ms in x.items():
            for k, v in ms.items():
                o[(m, he)][f"{muc[:3]}.{k}"].append(v)
        if "REPEATABLE_READ" in x and "SERIALIZABLE" in x:
            o[(m, he)]["tl"].append(100 * (x["SERIALIZABLE"]["commit_tps"] / x["REPEATABLE_READ"]["commit_tps"] - 1))

    def g(k, t, nd=1):
        v = [y for y in o.get(k, {}).get(t, []) if y is not None]
        return "-" if not v else f"{st.median(v):,.{nd}f}".replace(",", "_").replace(".", ",").replace("_", ".")

    print("| Mức nóng | Hệ | commit/s RR -> SER | SER so RR | Bị chặn % RR -> SER | Lần thử bị hủy % RR -> SER | "
          "p95 ghi ms RR -> SER | Công bằng RR -> SER | PG SSI / cập nhật /1.000 (SER) | MySQL deadlock /1.000 (SER) |")
    print("|" + "---|" * 10)
    for m in [x for x in THU_TU if any(k[0] == x for k in o)]:
        for he in ("pg", "my"):
            k = (m, he)
            co_che = (f"{g(k, 'SER.ssi_1000')} / {g(k, 'SER.cap_nhat_1000')}" if he == "pg" else "")
            dl = g(k, "SER.deadlock_1000") if he == "my" else ""
            print(f"| {m} | {he} | {g(k, 'REP.commit_tps', 0)} -> {g(k, 'SER.commit_tps', 0)} | {g(k, 'tl')}% | "
                  f"{g(k, 'REP.chan_pct')} -> {g(k, 'SER.chan_pct')} | {g(k, 'REP.huy_pct', 2)} -> {g(k, 'SER.huy_pct', 2)}"
                  f" | {g(k, 'REP.p95_ghi', 2)} -> {g(k, 'SER.p95_ghi', 2)} | {g(k, 'REP.cong_bang', 2)} -> "
                  f"{g(k, 'SER.cong_bang', 2)} | {co_che} | {dl} |")


if __name__ == "__main__":
    main()
