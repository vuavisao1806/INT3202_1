"""Đặt cạnh nhau số của nhóm (máy Linux, tmpfs) và số chạy lại trên máy Windows (đĩa).

Nhóm: đọc summary.csv do script tạo ra (trung vị 3 lần, tỉ số = trung vị / trung vị).
Windows: đọc runs.jsonl. Mỗi thư mục con là một bước của chay_ke_hoach.py (một điểm đo, mọi cấu hình chạy
sát nhau), nên tỉ số SSI/SI, SER/RR, ac0/ac1 tính theo cặp trong từng bước rồi lấy trung vị qua 2 vòng;
ghi kèm khoảng [nhỏ nhất–lớn nhất].
Chỉ so tỉ số trong cùng một hệ và dấu hiệu định tính; số tuyệt đối giữa hai máy, và giữa hai hệ trên máy
Windows, không so được (PG trong Docker, MySQL cài thẳng).

Dùng: PYTHONUTF8=1 python doi_chieu.py > ket_qua/doi_chieu.md
"""
import csv
import glob
import json
import os
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
NHOM = HERE.parent          # bản gốc của nhóm nằm ngay cạnh thư mục chay_windows


def doc_csv(pattern):
    rows = []
    for f in sorted(glob.glob(str(pattern))):
        rows += list(csv.DictReader(open(f, encoding="utf8")))
    return rows


def doc_runs(exp):
    """{thư mục bước: [run, ...]}"""
    out = {}
    for f in sorted(glob.glob(str(HERE / "ket_qua" / exp / "*" / "runs.jsonl"))):
        out[f] = [json.loads(x) for x in open(f, encoding="utf8") if x.strip()]
    return out


def so(x, nd=2):
    try:
        return f"{float(x):,.{nd}f}".replace(",", " ")
    except (TypeError, ValueError):
        return "-"


def kh(vals, nd=2):
    """trung vị [min–max]"""
    v = [x for x in vals if x is not None]
    if not v:
        return "-"
    if len(v) == 1:
        return so(v[0], nd)
    return f"{so(st.median(v), nd)} [{so(min(v), nd)}–{so(max(v), nd)}]"


def bang(tieu_de, cot, dong, ghi_chu=None):
    print(f"\n### {tieu_de}\n")
    if ghi_chu:
        print(ghi_chu + "\n")
    print("| " + " | ".join(cot) + " |")
    print("|" + "---|" * len(cot))
    for d in dong:
        print("| " + " | ".join(str(x) for x in d) + " |")


def ti_le(a, b):
    try:
        return float(a) / float(b) if float(b) else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ SIBench
def sibench():
    k = {(r["config"], r["rows"], r["workers"]): r for r in doc_csv(NHOM / "sibench/results/*/summary.csv")}
    dong = []
    for n in ("10", "100", "1000", "10000"):
        for w in ("1", "4", "16"):
            g = lambda c, m="committed_tps": k.get((c, n, w), {}).get(m)  # noqa: E731
            ab, cm = float(g("pg-ssi", "aborted_attempts") or 0), float(g("pg-ssi") or 0) * 60
            dong.append([n, w, so(ti_le(g("pg-ssi"), g("pg-si"))), so(100 * ab / max(1, ab + cm), 1),
                         so(ti_le(g("my-ser-ac0"), g("my-ser-ac1"))), so(g("my-ser-ac0", "p95_all_ms")),
                         so(g("pg-ssi", "p95_all_ms"))])
    cot = ["N", "worker", "pg-ssi / pg-si", "pg-ssi lần thử bị hủy %", "my-ac0 / my-ac1", "my-ac0 p95 ms",
           "pg-ssi p95 ms"]
    bang("SIBench, nhóm (tmpfs)", cot, dong)

    theo = defaultdict(lambda: defaultdict(list))
    for _, runs in doc_runs("sibench").items():
        c = {r["config"]: r for r in runs}
        if not c:
            continue
        r0 = runs[0]
        key = (r0["rows"], r0["workers"])
        t = theo[key]
        t["ssi"].append(ti_le(c.get("pg-ssi", {}).get("committed_tps"), c.get("pg-si", {}).get("committed_tps")))
        t["ac"].append(ti_le(c.get("my-ser-ac0", {}).get("committed_tps"), c.get("my-ser-ac1", {}).get("committed_tps")))
        if "pg-ssi" in c:
            x = c["pg-ssi"]
            t["huy"].append(100 * x["aborted_attempts"] / max(1, x["aborted_attempts"] + x["committed"]))
            t["p95_ssi"].append(x["latency_ms"]["all"]["p95"])
        if "my-ser-ac0" in c:
            t["p95_ac0"].append(c["my-ser-ac0"]["latency_ms"]["all"]["p95"])
    dong = [[n, w, kh(t["ssi"]), kh(t["huy"], 1), kh(t["ac"]), kh(t["p95_ac0"]), kh(t["p95_ssi"])]
            for (n, w), t in sorted(theo.items())]
    bang("SIBench, Windows (đĩa)", cot, dong)


# ------------------------------------------------- SmallBank và DBT-2++
def theo_moc(exp, path_nhom, khoa_csv, khoa_run, gia_tri, ten):
    cfgs = ["pg-ssi", "pg-ssi-noro", "my-ser"]
    moc = {"pg-ssi": "pg-si", "pg-ssi-noro": "pg-si", "my-ser": "my-rr"}
    cot = [khoa_csv, "pg-si hủy %"] + sum(([f"{c} / {moc[c]}", f"{c} hủy %"] for c in cfgs), []) + ["my-rr hủy %"]
    k = {(r["config"], r[khoa_csv]): r for r in doc_csv(path_nhom)}
    dong = []
    for v in gia_tri:
        h = [v, so(k.get(("pg-si", v), {}).get("abort_rate_pct"))]
        for c in cfgs:
            r = k.get((c, v), {})
            h += [so(r.get("norm_own_baseline"), 3), so(r.get("abort_rate_pct"))]
        dong.append(h + [so(k.get(("my-rr", v), {}).get("abort_rate_pct"))])
    bang(f"{ten}, nhóm (tmpfs)", cot, dong)

    theo = defaultdict(lambda: defaultdict(list))
    for _, runs in doc_runs(exp).items():
        c = {r["config"]: r for r in runs}
        if not c:
            continue
        v = str(runs[0][khoa_run])
        for x, r in c.items():
            theo[v][f"huy_{x}"].append(r["abort_rate_pct"])
        for x in cfgs:
            if x in c and moc[x] in c:
                theo[v][f"tl_{x}"].append(ti_le(c[x]["completed_tps"], c[moc[x]]["completed_tps"]))
    dong = []
    for v in gia_tri:
        t = theo.get(v)
        if not t:
            continue
        h = [v, kh(t["huy_pg-si"])]
        for x in cfgs:
            h += [kh(t[f"tl_{x}"], 3), kh(t[f"huy_{x}"])]
        dong.append(h + [kh(t["huy_my-rr"])])
    bang(f"{ten}, Windows (đĩa)", cot, dong)


# ------------------------------------------------------------------ Bán vé
def ticket():
    for nguon, rows in (("nhóm (tmpfs)", doc_csv(NHOM / "ticket/results/*/summary.csv")),
                        ("Windows (đĩa; số vé và số yêu cầu chia 10)", doc_csv(HERE / "ket_qua/ticket/*/summary.csv"))):
        k = {(r["config"], r["mode"], r["cost"], r["users"], r["workers"]): r for r in rows}
        for mode, cost, users in sorted({(r["mode"], r["cost"], r["users"]) for r in rows}):
            dong = []
            for w in ("1", "4", "16", "32", "64"):
                a, b, m = (k.get((c, mode, cost, users, w)) or {} for c in ("pg-si", "pg-ssi", "my-ser"))
                if not b:
                    continue
                trio = lambda key, nd=0: " / ".join(so(x.get(key), nd) for x in (a, b, m))  # noqa: E731
                dong.append([w, trio("tickets_per_s_sale"),
                             so(ti_le(m.get("tickets_per_s_sale"), b.get("tickets_per_s_sale"))),
                             trio("oversell_total"), trio("failed"), trio("abort_rate_pct", 1),
                             " / ".join(so(x.get("p95_buy_ms"), 1) for x in (b, m))])
            bang(f"Bán vé {mode} {cost}, {users} yêu cầu, {nguon}",
                 ["worker", "vé/s SI / SSI / MySQL", "MySQL / SSI", "bán vượt SI / SSI / MySQL",
                  "yêu cầu thất bại", "lần thử bị hủy %", "p95 mua ms SSI / MySQL"], dong)


def tham_do():
    f = HERE / "ket_qua" / "tham_do.csv"
    if not f.exists():
        return
    rows = list(csv.DictReader(open(f, encoding="utf8")))
    pg = [float(r["pg_rtt_ms"]) for r in rows if r["pg_rtt_ms"] not in ("", "None")]
    my = [float(r["my_rtt_ms"]) for r in rows if r["my_rtt_ms"] not in ("", "None")]
    print(f"\nĐộ trễ round trip đo trước {len(rows)} bước (trung vị, ms): PostgreSQL {kh(pg, 2)}, MySQL {kh(my, 2)}.")


def main():
    sys.stdout.reconfigure(encoding="utf8")
    print("# Đối chiếu SSI_vs_SI: máy của nhóm (Linux, tmpfs) và máy Windows (đĩa)")
    tham_do()
    sibench()
    theo_moc("smallbank", NHOM / "smallbank/results/*/summary.csv", "hot", "hot_label",
             ["10", "100", "1000", "10000", "all"], "SmallBank")
    theo_moc("dbt2pp", NHOM / "dbt2pp/results/*/summary.csv", "ro_pct", "ro_label",
             ["0", "std", "20", "40", "60", "80", "100"], "DBT-2++")
    ticket()


if __name__ == "__main__":
    main()
