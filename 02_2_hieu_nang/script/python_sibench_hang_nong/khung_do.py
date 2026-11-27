"""Khung đo dùng chung cho 03_do_chinh_thuc_sibench.py và 04_thu_hang_nong.py.

Mỗi tiến trình khách giữ một kết nối và chạy transaction liên tục tới hết thời gian. Gặp lỗi tuần tự hóa,
deadlock hoặc hết thời gian chờ khóa thì chạy lại đúng transaction đó. Độ trễ tính từ lần thử đầu tới lần
commit thành công (gồm cả thời gian chờ khóa và các lần chạy lại). Chỉ tính trong cửa sổ đo (bỏ LAM_NONG
giây đầu): lỗi tính theo lúc xảy ra, transaction tính theo lúc commit; transaction còn dở lúc hết giờ được
tính vào p95 với độ trễ cắt tại lúc hết giờ (bản đầu đếm theo lúc bắt đầu nên bỏ sót transaction bị kẹt
từ lúc làm nóng: ket_qua_thu_hang_nong_dem_sai.json).

Số lần chạy lại được tách theo nguyên nhân dựa vào mã lỗi và thông điệp:
  pg_ssi                 40001 "could not serialize access due to read/write dependencies" (do SSI phát hiện)
  pg_cap_nhat_dong_thoi  40001 "could not serialize access due to concurrent update/delete" (hai transaction
                         sửa cùng dòng, luật của snapshot isolation, có cả ở REPEATABLE READ)
  pg_deadlock            40P01
  my_deadlock            1213
  my_het_gio_cho         1205
Chờ khóa: một tiến trình lấy mẫu mỗi 50 ms số transaction đang chờ khóa (PG: pg_stat_activity với
wait_event_type = 'Lock'; MySQL: information_schema.INNODB_TRX với trx_state = 'LOCK WAIT').
MySQL có thêm bộ đếm chính xác Innodb_row_lock_waits, Innodb_row_lock_time, lock_deadlocks, lock_timeouts."""
import multiprocessing as mp
import random
import re
import time

import ket_noi

LAY_MAU_GIAY = 0.05


def phan_loai_loi(e):
    """Tên nguyên nhân nếu là lỗi phải chạy lại transaction, ngược lại None."""
    ma = getattr(e, "pgcode", None)
    if ma is not None:
        tb = str(e)
        if ma == "40001":
            if "read/write dependencies" in tb:
                return "pg_ssi"
            if "concurrent update" in tb or "concurrent delete" in tb:
                return "pg_cap_nhat_dong_thoi"
            return "pg_40001_khac"
        return "pg_deadlock" if ma == "40P01" else None
    ma = e.args[0] if getattr(e, "args", None) else None
    return {1213: "my_deadlock", 1205: "my_het_gio_cho"}.get(ma)


def ly_do_ssi(e):
    """Dòng 'Reason code' trong DETAIL của lỗi SSI, đã bỏ số hiệu transaction."""
    ct = getattr(getattr(e, "diag", None), "message_detail", None) or ""
    return re.sub(r"\d+", "N", ct.strip())[:100]


def khach(he, muc, chon, chay, ts, t_bd, t_kt, lam_nong, hang, seed):
    rnd = random.Random(seed)
    c = ket_noi.pg() if he == "pg" else ket_noi.mysql()
    cur = c.cursor()
    if he == "my":
        cur.execute(f"SET SESSION TRANSACTION ISOLATION LEVEL {muc}")
    t_do = t_bd + lam_nong
    # Chỉ tính những gì xảy ra trong cửa sổ đo [t_do, t_kt): lỗi tính theo lúc xảy ra; transaction tính khi
    # commit trong cửa sổ (độ trễ từ lần thử đầu, kể cả khi lần thử đầu nằm trong lúc làm nóng). Transaction
    # chưa xong lúc hết giờ (đang chạy lại hoặc đang chờ khóa) được ghi vào "dang_do" với độ trễ cắt tại t_kt,
    # để transaction bị kẹt lâu không bị bỏ sót khỏi p95.
    kq = {"tre": {}, "tre_cat": {}, "thu_lai": {}, "loi": {}, "ly_do_ssi": {}, "commit": 0, "dang_do": 0}
    while time.time() < t_bd:
        time.sleep(0.001)
    while time.time() < t_kt:
        loai, x = chon(rnd, ts)
        bat_dau = time.time()
        xong = False
        while True:
            try:
                cur.execute(f"BEGIN ISOLATION LEVEL {muc}" if he == "pg" else "START TRANSACTION")
                chay(cur, loai, x, ts)
                cur.execute("COMMIT")
                xong = True
                break
            except Exception as e:
                lop = phan_loai_loi(e)
                try:
                    cur.execute("ROLLBACK")
                except Exception:
                    pass
                if lop is None:
                    raise
                bay_gio = time.time()
                if t_do <= bay_gio < t_kt:
                    kq["loi"][lop] = kq["loi"].get(lop, 0) + 1
                    kq["thu_lai"][loai] = kq["thu_lai"].get(loai, 0) + 1
                    if lop == "pg_ssi":
                        r = ly_do_ssi(e)
                        kq["ly_do_ssi"][r] = kq["ly_do_ssi"].get(r, 0) + 1
                if bay_gio >= t_kt:
                    break
        ket_thuc = time.time()
        if xong and t_do <= ket_thuc < t_kt:
            kq["tre"].setdefault(loai, []).append((ket_thuc - bat_dau) * 1000)
            kq["commit"] += 1
        elif ket_thuc >= t_kt and t_kt - bat_dau > 0 and t_kt > t_do:
            kq["tre_cat"].setdefault(loai, []).append((t_kt - bat_dau) * 1000)
            kq["dang_do"] += 1
    c.close()
    hang.put(kq)


def dem_may_chu(cur, he):
    if he != "my":
        return {}
    cur.execute("SHOW GLOBAL STATUS WHERE Variable_name IN ('Innodb_row_lock_waits','Innodb_row_lock_time')")
    d = {k: int(v) for k, v in cur.fetchall()}
    cur.execute("SELECT NAME, COUNT FROM information_schema.INNODB_METRICS "
                "WHERE NAME IN ('lock_deadlocks','lock_timeouts')")
    d.update({k: int(v) for k, v in cur.fetchall()})
    return d


def lay_mau(he, t_do, t_kt, hang):
    c = ket_noi.pg() if he == "pg" else ket_noi.mysql()
    cur = c.cursor()
    sql = ("SELECT count(*) FROM pg_stat_activity WHERE datname = 'ssilab' AND wait_event_type = 'Lock'"
           if he == "pg" else "SELECT count(*) FROM information_schema.INNODB_TRX WHERE trx_state = 'LOCK WAIT'")
    while time.time() < t_do:
        time.sleep(0.002)
    truoc = dem_may_chu(cur, he)
    mau = tong = 0
    while time.time() < t_kt:
        if he == "my":  # MySQL đã có bộ đếm chính xác; truy vấn INNODB_TRX khi có hàng nghìn khóa vừa tốn
            time.sleep(0.01)  # vừa bỏ sót các lần chờ ngắn (bản thử ra 0 dù có 2.711 lần chờ), nên không lấy mẫu
            continue
        cur.execute(sql)
        tong += cur.fetchone()[0]
        mau += 1
        time.sleep(LAY_MAU_GIAY)
    sau = dem_may_chu(cur, he)
    c.close()
    hang.put({"_mau": True, "so_mau": mau, "tong": tong, "may_chu": {k: sau[k] - truoc.get(k, 0) for k in sau}})


def phan_vi(x, q):
    if not x:
        return None
    x = sorted(x)
    return round(x[min(len(x) - 1, int(q * len(x)))], 2)


def mot_lan_do(he, muc, so_khach, chon, chay, ts, thoi_gian, lam_nong=3, seed0=0):
    hang = mp.Queue()
    t_bd = time.time() + 3
    t_kt = t_bd + lam_nong + thoi_gian
    ps = [mp.Process(target=khach, args=(he, muc, chon, chay, ts, t_bd, t_kt, lam_nong, hang, seed0 * 100 + i))
          for i in range(so_khach)]
    ps.append(mp.Process(target=lay_mau, args=(he, t_bd + lam_nong, t_kt, hang)))
    for x in ps:
        x.start()
    kq = [hang.get() for _ in ps]
    for x in ps:
        x.join()
    mau = next(r for r in kq if "_mau" in r)
    kq = [r for r in kq if "_mau" not in r]
    tre, tre_cat, thu_lai, loi, ly_do = {}, {}, {}, {}, {}
    for r in kq:
        for d_ra, d_vao in ((tre, r["tre"]), (tre_cat, r["tre_cat"])):
            for k, v in d_vao.items():
                d_ra.setdefault(k, []).extend(v)
        for d_ra, d_vao in ((thu_lai, r["thu_lai"]), (loi, r["loi"]), (ly_do, r["ly_do_ssi"])):
            for k, v in d_vao.items():
                d_ra[k] = d_ra.get(k, 0) + v
    tong_commit = sum(len(v) for v in tre.values())
    loai_ds = sorted(set(tre) | set(tre_cat))
    out = {"he": he, "muc": muc, "so_khach": so_khach, "tham_so": ts, "thoi_gian": thoi_gian,
           "tps": round(tong_commit / thoi_gian, 1),
           "theo_loai": {k: {"tps": round(len(tre.get(k, [])) / thoi_gian, 1),
                             "p50": phan_vi(tre.get(k, []) + tre_cat.get(k, []), .5),
                             "p95": phan_vi(tre.get(k, []) + tre_cat.get(k, []), .95),
                             "p99": phan_vi(tre.get(k, []) + tre_cat.get(k, []), .99),
                             "max": round(max(tre.get(k, []) + tre_cat.get(k, [])), 1),
                             "thu_lai": thu_lai.get(k, 0), "dang_do": len(tre_cat.get(k, []))} for k in loai_ds},
           "thu_lai_tren_1000_commit": round(1000 * sum(thu_lai.values()) / max(1, tong_commit), 2),
           "loi": loi, "ly_do_ssi": ly_do,
           "commit_moi_khach": sorted(r["commit"] for r in kq), "dang_do_luc_het_gio": sum(r["dang_do"] for r in kq),
           "phien_cho_khoa_tb": round(mau["tong"] / max(1, mau["so_mau"]), 3), "so_mau": mau["so_mau"],
           "may_chu": mau["may_chu"]}
    return out


def dong_tom_tat(r, nhan):
    tl = " | ".join(f"{k} {v['tps']}/s p95 {v['p95']} ms" for k, v in sorted(r["theo_loai"].items()))
    mc = r["may_chu"]
    cho = (f"chờ {mc.get('Innodb_row_lock_waits')} lần, {mc.get('Innodb_row_lock_time')} ms, "
           f"deadlock {mc.get('lock_deadlocks')}" if mc else "")
    return (f"{nhan} {r['he']} {r['muc']:15s}: {r['tps']:8.1f} tx/s | {tl} | chạy lại/1000 "
            f"{r['thu_lai_tren_1000_commit']} {r['loi']} | commit/khách {r['commit_moi_khach']} | phiên chờ tb "
            f"{r['phien_cho_khoa_tb']} {cho}")
