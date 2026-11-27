"""Tổng hợp và vẽ biểu đồ đợt 3 (ra/<đợt>/ket_qua.jsonl của quet_smallbank_3.py).

Các đại lượng không phụ thuộc tốc độ máy (so thẳng được giữa hai hệ):
- thông lượng giao dịch SER so với RR (%), ghép cặp trong từng lần lặp rồi lấy trung vị;
- % thời gian phiên bị chặn = số phiên đang chờ khóa (lấy mẫu) / tổng số phiên;
  MySQL có thêm bản tính từ bộ đếm Innodb_row_lock_time để đối chiếu;
- % lần thử bị hủy (hệ hủy rồi chạy lại) của các phiên giao dịch và của phiên báo cáo;
- p95 SER so với RR (số lần), độ công bằng (commit của phiên ít nhất / nhiều nhất).
Số tuyệt đối (commit/s, ms) chỉ để tham khảo trong cùng hệ.

Dùng: python tong_hop_3.py <đợt> [--ve thư_mục_hình]
"""
import json
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf8")
GOC = Path(__file__).resolve().parent


def tong(x):
    return sum(x.values())


def chi_so(d):
    g = d["giao_dich"]
    tt = g["trang_thai"]
    comp, ab, rj, ux = (tt.get(k, {}) for k in ("completed", "aborted", "rejected", "unexpected"))
    commit = sum(n * comp.get(t, 0) / max(comp.get(t, 0) + ab.get(t, 0) + ux.get(t, 0), 1)
                 for t, n in g["moi_loai"].items())
    phien = d["khach_gd"] + d["khach_bc"]
    m = {"commit_tps": commit / d["giay"],
         "huy_pct": 100 * tong(rj) / max(tong(comp) + tong(ab) + tong(rj) + tong(ux), 1),
         "loi": tong(ux),
         "p95_ghi": g["tre_ms"]["ghi"]["p95"],
         "p95_doc": g["tre_ms"].get("doc_diem", {}).get("p95"),
         "cong_bang": min(g["moi_khach"]) / max(g["moi_khach"]),
         "chan_pct": None if d.get("phien_cho_khoa_tb") is None else 100 * d["phien_cho_khoa_tb"] / phien}
    c_all = tong(comp)
    b = d.get("bao_cao")
    if b:
        bt = b["trang_thai"]
        bc, brj, bux = tong(bt.get("completed", {})), tong(bt.get("rejected", {})), tong(bt.get("unexpected", {}))
        c_all += bc
        m.update(bc_tps=b["so_tx"] / d["giay"], bc_p95=b["tre_ms"]["sao_ke"]["p95"],
                 bc_huy_pct=100 * brj / max(bc + brj + bux, 1), bc_loi=bux)
    mc = d["may_chu"]
    if d["he"] == "my":
        m["chan_dem_pct"] = 100 * mc.get("Innodb_row_lock_time", 0) / (phien * (d["giay"] + d["warmup"]) * 1000)
        m["cho_1000"] = 1000 * mc.get("Innodb_row_lock_waits", 0) / max(c_all, 1)
        m["ms_moi_lan_cho"] = mc.get("Innodb_row_lock_time", 0) / max(mc.get("Innodb_row_lock_waits", 0), 1)
        m["deadlock_1000"] = 1000 * mc.get("lock_deadlocks", 0) / max(c_all, 1)
        if m["chan_pct"] is None:
            m["chan_pct"] = m["chan_dem_pct"]
    else:
        ly = d.get("ly_do_huy_pg", {})
        m["ssi_1000"] = 1000 * ly.get("ssi", 0) / max(c_all, 1)
        m["cap_nhat_1000"] = 1000 * ly.get("cap_nhat_dong_thoi", 0) / max(c_all, 1)
        m["deadlock_1000"] = 1000 * ly.get("deadlock", 0) / max(c_all, 1)
    return m


def trung_vi(x):
    x = [v for v in x if v is not None]
    return st.median(x) if x else None


def tong_hop(dot):
    ds = [json.loads(x) for x in (GOC / "ra" / dot / "ket_qua.jsonl").read_text(encoding="utf8").splitlines()]
    theo = defaultdict(dict)
    for d in ds:
        theo[(d["phu"], d["he"], d["lan"])][d["muc"]] = chi_so(d)
    lan = defaultdict(lambda: defaultdict(list))  # (phu, he) -> tên -> [giá trị theo lần]
    for (phu, he, _), m in sorted(theo.items()):
        o = lan[(phu, he)]
        for muc, ms in m.items():
            for k, v in ms.items():
                o[f"{muc[:3]}.{k}"].append(v)
        r, s = m.get("REPEATABLE_READ"), m.get("SERIALIZABLE")
        if r and s:
            o["tl_commit_pct"].append(100 * (s["commit_tps"] / r["commit_tps"] - 1))
            o["tl_p95_ghi"].append(s["p95_ghi"] / r["p95_ghi"])
            if "bc_tps" in s:
                o["tl_bc_pct"].append(100 * (s["bc_tps"] / r["bc_tps"] - 1))
                o["tl_bc_p95"].append(s["bc_p95"] / r["bc_p95"])
    return {k: {t: {"tv": trung_vi(v), "cac_lan": v} for t, v in o.items()} for k, o in lan.items()}


def in_bang(th):
    def g(k, t, nd=1):
        v = th.get(k, {}).get(t, {}).get("tv")
        return "-" if v is None else f"{v:,.{nd}f}".replace(",", "_").replace(".", ",").replace("_", ".")

    phu = sorted({k[0] for k in th})
    print("\n## Thang không đơn vị (trung vị các lần lặp; RR -> SER)\n")
    print("| Phủ | Hệ | Thông lượng SER so RR | Bị chặn % | Lần thử bị hủy % | Báo cáo bị hủy % | "
          "p95 ghi SER/RR | p95 báo cáo SER/RR | Báo cáo/s SER so RR | Công bằng SER | cặp |")
    print("|" + "---|" * 11)
    for x in phu:
        for he in ("pg", "my"):
            k = (x, he)
            if k not in th:
                continue
            print(f"| {x}% | {he} | {g(k, 'tl_commit_pct')}% | {g(k, 'REP.chan_pct')} -> {g(k, 'SER.chan_pct')} | "
                  f"{g(k, 'REP.huy_pct', 2)} -> {g(k, 'SER.huy_pct', 2)} | {g(k, 'REP.bc_huy_pct', 2)} -> "
                  f"{g(k, 'SER.bc_huy_pct', 2)} | {g(k, 'tl_p95_ghi', 2)} | {g(k, 'tl_bc_p95', 2)} | "
                  f"{g(k, 'tl_bc_pct')}% | {g(k, 'SER.cong_bang', 2)} | {len(th[k].get('tl_commit_pct', {}).get('cac_lan', []))} |")
    print("\n## Cơ chế từng hệ (trung vị; RR -> SER; /1.000 commit của mọi phiên)\n")
    print("| Phủ | PG hủy SSI | PG hủy cập nhật đồng thời | PG deadlock | MySQL chờ khóa | MySQL ms/lần chờ | "
          "MySQL deadlock | MySQL bị chặn % (bộ đếm) |")
    print("|" + "---|" * 8)
    for x in phu:
        p, m = (x, "pg"), (x, "my")
        print(f"| {x}% | {g(p, 'REP.ssi_1000')} -> {g(p, 'SER.ssi_1000')} | {g(p, 'REP.cap_nhat_1000')} -> "
              f"{g(p, 'SER.cap_nhat_1000')} | {g(p, 'SER.deadlock_1000', 2)} | {g(m, 'REP.cho_1000', 0)} -> "
              f"{g(m, 'SER.cho_1000', 0)} | {g(m, 'SER.ms_moi_lan_cho')} | {g(m, 'REP.deadlock_1000', 2)} -> "
              f"{g(m, 'SER.deadlock_1000', 2)} | {g(m, 'REP.chan_dem_pct')} -> {g(m, 'SER.chan_dem_pct')} |")
    print("\n## Số tuyệt đối, chỉ so trong cùng hệ (trung vị; RR -> SER)\n")
    print("| Phủ | Hệ | Giao dịch commit/s | p95 ghi ms | p95 Balance ms | Báo cáo/s | p95 báo cáo ms | lỗi SER |")
    print("|" + "---|" * 8)
    for x in phu:
        for he in ("pg", "my"):
            k = (x, he)
            print(f"| {x}% | {he} | {g(k, 'REP.commit_tps', 0)} -> {g(k, 'SER.commit_tps', 0)} | {g(k, 'REP.p95_ghi', 2)}"
                  f" -> {g(k, 'SER.p95_ghi', 2)} | {g(k, 'REP.p95_doc', 2)} -> {g(k, 'SER.p95_doc', 2)} | "
                  f"{g(k, 'REP.bc_tps')} -> {g(k, 'SER.bc_tps')} | {g(k, 'REP.bc_p95', 2)} -> {g(k, 'SER.bc_p95', 2)}"
                  f" | {g(k, 'SER.loi', 0)} + {g(k, 'SER.bc_loi', 0)} |")


def ve(th, thu_muc):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9.5, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.edgecolor": "#c3c2b7", "axes.grid": True,
                         "grid.color": "#e1e0d9", "grid.linewidth": 0.8, "xtick.color": "#52514e",
                         "ytick.color": "#52514e", "axes.labelcolor": "#52514e"})
    mau = {"pg": "#2a78d6", "my": "#eb6834"}
    ten = {"pg": "PostgreSQL", "my": "MySQL"}
    phu = sorted({k[0] for k in th})
    xs = list(range(len(phu)))
    nhan_x = [f"{x}%" for x in phu]
    thu_muc = Path(thu_muc)
    thu_muc.mkdir(parents=True, exist_ok=True)

    def duong(ax, t, he, kieu="-", dx=0.0, cham=True, nhan=None, chi_co_bao_cao=False):
        pts = [(i, th[(x, he)][t]) for i, x in enumerate(phu)
               if (x, he) in th and t in th[(x, he)] and th[(x, he)][t]["tv"] is not None
               and not (chi_co_bao_cao and x == 0)]
        if not pts:
            return
        rr = kieu != "-"
        ax.plot([i for i, _ in pts], [o["tv"] for _, o in pts], kieu, color=mau[he], lw=1.3 if rr else 2,
                alpha=0.6 if rr else 1, marker=None if rr else "o", ms=5, mec="white", mew=1.2, label=nhan,
                zorder=3, solid_capstyle="round")
        if cham:
            for i, o in pts:
                v = [y for y in o["cac_lan"] if y is not None]
                ax.scatter([i + dx] * len(v), v, s=10, color=mau[he], alpha=0.35, lw=0, zorder=2)

    def truc(ax, tieu_de, nhan_y):
        ax.set_xticks(xs, nhan_x)
        ax.set_title(tieu_de, fontsize=10, loc="left", color="#0b0b0b")
        ax.set_ylabel(nhan_y)
        ax.set_xlabel("Báo cáo phủ (% số khách)")
        ax.grid(axis="x", visible=False)

    # Hình 1: ba thang không đơn vị
    fig, axs = plt.subplots(1, 3, figsize=(11.5, 3.7))
    for he, dx in (("pg", -0.08), ("my", 0.08)):
        duong(axs[0], "tl_commit_pct", he, dx=dx, nhan=ten[he])
        duong(axs[1], "SER.chan_pct", he, dx=dx, nhan=f"{ten[he]} SER")
        duong(axs[1], "REP.chan_pct", he, "--", cham=False, nhan=f"{ten[he]} RR")
        duong(axs[2], "SER.huy_pct", he, dx=dx, nhan=f"{ten[he]} SER")
        duong(axs[2], "REP.huy_pct", he, "--", cham=False, nhan=f"{ten[he]} RR")
    axs[0].axhline(0, color="#898781", lw=1)
    truc(axs[0], "(a) Thông lượng giao dịch: SER so với RR", "%")
    truc(axs[1], "(b) Thời gian phiên bị chặn chờ khóa", "% thời gian")
    truc(axs[2], "(c) Lần thử bị hệ hủy (phiên giao dịch)", "% lần thử")
    h, l = axs[1].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=4, frameon=False, bbox_to_anchor=(0.5, 1.04), handlelength=3)
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    for duoi in ("pdf", "png"):
        fig.savefig(thu_muc / f"fig_22_thang_chung.{duoi}", dpi=170, bbox_inches="tight")
    plt.close(fig)

    # Hình 2: độ trễ và phiên báo cáo
    fig, axs = plt.subplots(2, 2, figsize=(9.5, 6.8))
    axs = axs.ravel()
    for he, dx in (("pg", -0.08), ("my", 0.08)):
        duong(axs[0], "tl_p95_ghi", he, dx=dx, nhan=ten[he])
        duong(axs[1], "tl_bc_p95", he, dx=dx, nhan=ten[he], chi_co_bao_cao=True)
        duong(axs[2], "tl_bc_pct", he, dx=dx, nhan=ten[he], chi_co_bao_cao=True)
        duong(axs[3], "SER.bc_huy_pct", he, dx=dx, nhan=ten[he], chi_co_bao_cao=True)
    for ax in axs[:2]:
        ax.axhline(1, color="#898781", lw=1)
        ax.set_yscale("log")
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}×"))
    axs[2].axhline(0, color="#898781", lw=1)
    truc(axs[0], "(a) p95 transaction ghi: SER / RR", "số lần (thang log)")
    truc(axs[1], "(b) p95 báo cáo: SER / RR", "số lần (thang log)")
    truc(axs[2], "(c) Số báo cáo mỗi giây: SER so với RR", "%")
    truc(axs[3], "(d) Báo cáo bị hệ hủy ở SER", "% lần thử")
    h, l = axs[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=2, frameon=False, bbox_to_anchor=(0.5, 1.02), handlelength=3)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    for duoi in ("pdf", "png"):
        fig.savefig(thu_muc / f"fig_22_do_tre.{duoi}", dpi=170, bbox_inches="tight")
    plt.close(fig)
    print(f"\nđã vẽ {thu_muc}/fig_22_thang_chung.(pdf|png), fig_22_do_tre.(pdf|png)")


def main():
    dot = sys.argv[1]
    th = tong_hop(dot)
    in_bang(th)
    (GOC / "ra" / dot / "tong_hop.json").write_text(
        json.dumps({f"{k[0]}|{k[1]}": v for k, v in sorted(th.items())}, ensure_ascii=False, indent=1),
        encoding="utf8")
    if "--ve" in sys.argv:
        ve(th, sys.argv[sys.argv.index("--ve") + 1])


if __name__ == "__main__":
    main()
