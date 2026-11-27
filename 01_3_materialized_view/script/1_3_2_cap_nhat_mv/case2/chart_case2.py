"""Biểu đồ 1.3.2 Case 2: tổng thời gian nạp 20.000 đơn hàng theo kích thước lô."""
import json
import statistics

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FixedLocator, FuncFormatter

R = json.load(open("results_case2.json"))
KS = [1, 10, 100, 1000, 20000]


def mean_total(strategy, k):
    return statistics.mean(r["total_s"] for r in R["runs"] if r["strategy"] == strategy and r["k"] == k)


A = [mean_total("A_refresh", k) for k in KS]
B = [mean_total("B_immv", k) for k in KS]

BLUE, ORANGE = "#2a78d6", "#eb6834"
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e4e3df"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10})
fig, ax = plt.subplots(figsize=(6.6, 3.6), dpi=200)

ax.plot(KS, A, color=BLUE, lw=2, marker="o", ms=6, markeredgecolor="white", markeredgewidth=1.3,
        label="A: nạp dữ liệu rồi REFRESH một lần", zorder=3)
ax.plot(KS, B, color=ORANGE, lw=2, marker="D", ms=5.5, markeredgecolor="white", markeredgewidth=1.3,
        label="B: nạp khi có IMMV (pg_ivm)", zorder=3)
ax.set_xscale("log")
ax.set_yscale("log")
ax.set_xlim(0.6, 45000)
ax.set_ylim(1, 300)
ax.xaxis.set_major_locator(FixedLocator(KS))
ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{int(v):,}".replace(",", ".")))
ax.yaxis.set_major_locator(FixedLocator([1, 3, 10, 30, 100, 300]))
ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g} s"))
ax.minorticks_off()
ax.set_xlabel("Số đơn hàng trong mỗi lệnh INSERT (kích thước lô k)", color=INK2)
ax.set_ylabel("Tổng thời gian (thang log)", color=INK2)
ax.grid(axis="y", color=GRID, lw=0.8)
ax.tick_params(colors=INK2, length=0)
for s in ("top", "right", "left"):
    ax.spines[s].set_visible(False)
ax.spines["bottom"].set_color("#bdbcb6")


def vn(v):
    return f"{v:.1f} s".replace(".", ",")


ax.annotate(vn(B[0]), (KS[0], B[0]), xytext=(8, 0), textcoords="offset points", va="center", color=INK, fontsize=8.5)
ax.annotate(vn(A[0]), (KS[0], A[0]), xytext=(0, -14), textcoords="offset points", ha="center", color=INK, fontsize=8.5)
ax.annotate(vn(B[-1]), (KS[-1], B[-1]), xytext=(0, -14), textcoords="offset points", ha="center", color=INK, fontsize=8.5)
ax.annotate(vn(A[-1]), (KS[-1], A[-1]), xytext=(0, 8), textcoords="offset points", ha="center", color=INK, fontsize=8.5)

leg = ax.legend(loc="upper right", frameon=False, fontsize=9)
for t in leg.get_texts():
    t.set_color(INK)
fig.tight_layout()
fig.savefig("fig_132_case2.pdf")
fig.savefig("fig_132_case2.png")
print("A", [round(x, 2) for x in A])
print("B", [round(x, 2) for x in B])
