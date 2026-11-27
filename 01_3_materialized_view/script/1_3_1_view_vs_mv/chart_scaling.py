"""Biểu đồ 1.3.1: thời gian truy vấn Q1 qua View, qua MV và thời gian REFRESH theo kích thước dữ liệu."""
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

DBS = [("mvlab_s05", 0.5), ("mvlab_s1", 1), ("mvlab", 2), ("mvlab_s4", 4)]
view, mv, refresh = [], [], []
for db, _ in DBS:
    d = json.load(open(f"results_view_vs_mv_{db}.json"))
    view.append(d["queries"]["Q1_toan_bo_bao_cao"]["view"]["median_ms"])
    mv.append(d["queries"]["Q1_toan_bo_bao_cao"]["mv"]["median_ms"])
    refresh.append(d["refresh_ms"]["median_ms"])
x = [s for _, s in DBS]

BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e4e3df"

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10})
fig, ax = plt.subplots(figsize=(6.6, 3.7), dpi=200)
fig.patch.set_facecolor("white")
ax.set_facecolor("white")

ax.plot(x, refresh, color=AQUA, lw=2, ls=(0, (4, 3)), marker="s", ms=6, label="REFRESH MATERIALIZED VIEW",
        markeredgecolor="white", markeredgewidth=1.5, zorder=2)
ax.plot(x, view, color=BLUE, lw=2, marker="o", ms=5, label="Truy vấn qua View",
        markeredgecolor="white", markeredgewidth=1.2, zorder=3)
ax.plot(x, mv, color=ORANGE, lw=2, marker="D", ms=5.5, label="Truy vấn qua Materialized View",
        markeredgecolor="white", markeredgewidth=1.5, zorder=3)

ax.set_yscale("log")
ax.set_ylim(2, 60000)
ax.set_xlim(0.3, 5.3)
ax.set_xticks(x)
ax.set_xticklabels(["0,5", "1", "2", "4"])
ax.yaxis.set_major_formatter(FuncFormatter(
    lambda v, _: f"{v/1000:g} s" if v >= 1000 else f"{v:g} ms"))
ax.set_xlabel("Số đơn hàng (triệu); số dòng hàng ≈ 3 × số đơn", color=INK2)
ax.set_ylabel("Thời gian (thang log)", color=INK2)
ax.grid(axis="y", which="major", color=GRID, lw=0.8)
ax.tick_params(colors=INK2, length=0)
for s in ("top", "right", "left"):
    ax.spines[s].set_visible(False)
ax.spines["bottom"].set_color("#bdbcb6")

# nhãn chọn lọc ở điểm cuối mỗi đường
def vn(v, unit):
    return (f"{v/1000:.1f} s" if unit == "s" else f"{v:.1f} ms").replace(".", ",")
ax.annotate("REFRESH " + vn(refresh[-1], "s"), (x[-1], refresh[-1]), xytext=(8, 5),
            textcoords="offset points", ha="left", va="bottom", color=INK, fontsize=8.5)
ax.annotate("View " + vn(view[-1], "s"), (x[-1], view[-1]), xytext=(8, -4),
            textcoords="offset points", ha="left", va="top", color=INK, fontsize=8.5)
ax.annotate("MV " + vn(mv[-1], "ms"), (x[-1], mv[-1]), xytext=(8, 0),
            textcoords="offset points", ha="left", va="center", color=INK, fontsize=8.5)
ax.minorticks_off()

leg = ax.legend(loc="center left", bbox_to_anchor=(0.0, 0.55), frameon=False, fontsize=9)
for t in leg.get_texts():
    t.set_color(INK)
fig.tight_layout()
fig.savefig("fig_131_scaling.pdf")
fig.savefig("fig_131_scaling.png")
