"""Demo bất thường tuần tự hóa (serialization anomaly) ở 4 cấu hình:
PostgreSQL REPEATABLE READ (snapshot isolation), PostgreSQL SERIALIZABLE (SSI),
MySQL REPEATABLE READ (mặc định), MySQL SERIALIZABLE (khóa).

Kịch bản 1 - write skew (Ports & Grittner 2012, ví dụ 1): quy tắc "luôn còn ít nhất 1 bác sĩ trực".
  A và B cùng đếm số bác sĩ đang trực (2), rồi mỗi người cho một bác sĩ khác nhau nghỉ.
Kịch bản 2 - bất thường do transaction chỉ đọc (Ports & Grittner 2012, ví dụ 2, "batch processing"):
  T2 (thêm biên lai) đọc số lô hiện tại = 1; T3 (đóng lô) tăng số lô lên 2 và commit;
  T1 (báo cáo, CHỈ ĐỌC) đọc số lô = 2 rồi cộng tổng lô 1; sau đó T2 mới thêm biên lai vào lô 1.
  Báo cáo đã "chốt" tổng lô 1 nhưng tổng đó lại đổi sau -> không khớp thứ tự tuần tự nào.

Mỗi phiên chạy trong một luồng riêng; mỗi bước được chờ tối đa CHO_BUOC giây, quá thời gian thì ghi
"đang chờ khóa" và chuyển sang bước sau (phiên đó tiếp tục khi được cấp khóa).
Dùng: python 01_demo_bat_thuong.py [file_json]"""
import json
import queue
import sys
import threading
import time

import ket_noi

sys.stdout.reconfigure(encoding="utf8", line_buffering=True)
FILE_OUT = sys.argv[1] if len(sys.argv) > 1 else "ket_qua_demo.json"
CHO_BUOC = 1.5


class Phien(threading.Thread):
    """Một phiên CSDL chạy các lệnh được gửi vào hàng đợi theo thứ tự."""

    def __init__(self, ten, he, muc):
        super().__init__(daemon=True)
        self.ten, self.he, self.muc = ten, he, muc
        self.vao, self.ra = queue.Queue(), queue.Queue()
        self.conn = ket_noi.pg() if he == "pg" else ket_noi.mysql()
        if he == "my":
            cur = self.conn.cursor()
            cur.execute(f"SET SESSION TRANSACTION ISOLATION LEVEL {muc}")
            cur.execute("SET SESSION innodb_lock_wait_timeout = 10")
        self.start()

    def run(self):
        cur = self.conn.cursor()
        hong = False  # transaction đã bị hủy: bỏ qua các lệnh còn lại cho tới BEGIN kế tiếp
        while True:
            sql = self.vao.get()
            if sql is None:
                break
            t0 = time.perf_counter()
            if sql == "BEGIN":
                hong = False
            elif hong:
                self.ra.put(("bo_qua", "transaction đã bị hủy trước đó", 0.0))
                continue
            try:
                if sql == "BEGIN":
                    sql_that = f"BEGIN ISOLATION LEVEL {self.muc}" if self.he == "pg" else "START TRANSACTION"
                    cur.execute(sql_that)
                else:
                    cur.execute(sql)
                kq = cur.fetchall() if cur.description else None
                self.ra.put(("ok", kq, time.perf_counter() - t0))
            except Exception as e:  # lỗi tuần tự hóa / deadlock / hết thời gian chờ khóa
                ma = getattr(e, "pgcode", None) or (e.args[0] if e.args else "")
                self.ra.put(("loi", f"{ma}: {str(e).splitlines()[0][:120]}", time.perf_counter() - t0))
                hong = True
                try:
                    cur.execute("ROLLBACK")
                except Exception:
                    pass

    def gui(self, sql):
        self.vao.put(sql)


def chay_kich_ban(he, muc, buoc, chuan_bi, kiem_tra):
    """buoc: danh sách (tên phiên, sql). Trả về nhật ký từng bước và kết quả kiểm tra cuối."""
    c = ket_noi.pg() if he == "pg" else ket_noi.mysql()
    cur = c.cursor()
    for s in chuan_bi:
        cur.execute(s)
    phien = {t: Phien(t, he, muc) for t in sorted({b[0] for b in buoc})}
    cho = {t: 0 for t in phien}  # số kết quả còn nợ của mỗi phiên (bước đang chờ khóa)
    nhat_ky = []

    def nhan(t, timeout):
        try:
            r = phien[t].ra.get(timeout=timeout)
            cho[t] -= 1
            return r
        except queue.Empty:
            return None

    for t, sql in buoc:
        # bước trước của phiên này còn chờ khóa thì lệnh mới xếp hàng sau nó
        phien[t].gui(sql)
        cho[t] += 1
        r = nhan(t, CHO_BUOC) if cho[t] == 1 else None
        if r is None:
            nhat_ky.append({"phien": t, "sql": sql, "ket_qua": "đang chờ khóa"})
            print(f"    {t}: {sql}  -> ĐANG CHỜ KHÓA")
        else:
            nhat_ky.append({"phien": t, "sql": sql, "ket_qua": r[0], "chi_tiet": str(r[1]), "giay": round(r[2], 3)})
            print(f"    {t}: {sql}  -> {r[0]} {r[1]} ({r[2]:.2f} s)")
        # các phiên khác có bước chờ khóa vừa được giải phóng
        for t2 in phien:
            while t2 != t and cho[t2] > 0:
                r2 = nhan(t2, 0.5)
                if r2 is None:
                    break
                nhat_ky.append({"phien": t2, "sql": "(bước đang chờ trước đó)", "ket_qua": r2[0],
                                "chi_tiet": str(r2[1]), "giay": round(r2[2], 3)})
                print(f"    {t2}: (bước đang chờ trước đó) -> {r2[0]} {r2[1]} ({r2[2]:.2f} s)")
    for t2 in phien:  # đợi các bước còn treo
        while cho[t2] > 0:
            r2 = nhan(t2, 15)
            if r2 is None:
                break
            nhat_ky.append({"phien": t2, "sql": "(bước đang chờ trước đó)", "ket_qua": r2[0],
                            "chi_tiet": str(r2[1]), "giay": round(r2[2], 3)})
            print(f"    {t2}: (bước đang chờ trước đó) -> {r2[0]} {r2[1]} ({r2[2]:.2f} s)")
    for p in phien.values():
        p.gui(None)
    cur.execute(kiem_tra)
    cuoi = cur.fetchall()
    c.close()
    return nhat_ky, [list(map(str, r)) for r in cuoi]


KB1 = {
    "chuan_bi": ["DROP TABLE IF EXISTS bac_si",
                 "CREATE TABLE bac_si (ten varchar(20) PRIMARY KEY, dang_truc boolean NOT NULL)",
                 "INSERT INTO bac_si VALUES ('Alice', true), ('Bob', true), ('Carol', false)"],
    "buoc": [("A", "BEGIN"), ("A", "SELECT count(*) FROM bac_si WHERE dang_truc"),
             ("B", "BEGIN"), ("B", "SELECT count(*) FROM bac_si WHERE dang_truc"),
             ("A", "UPDATE bac_si SET dang_truc = false WHERE ten = 'Alice'"),
             ("B", "UPDATE bac_si SET dang_truc = false WHERE ten = 'Bob'"),
             ("A", "COMMIT"), ("B", "COMMIT")],
    "kiem_tra": "SELECT count(*) AS so_bac_si_dang_truc FROM bac_si WHERE dang_truc",
}
KB2 = {
    "chuan_bi": ["DROP TABLE IF EXISTS bien_lai", "DROP TABLE IF EXISTS dieu_khien",
                 "CREATE TABLE dieu_khien (id int PRIMARY KEY, lo_hien_tai int NOT NULL)",
                 "INSERT INTO dieu_khien VALUES (1, 1)",
                 "CREATE TABLE bien_lai (id int PRIMARY KEY, lo int NOT NULL, so_tien int NOT NULL)",
                 "INSERT INTO bien_lai VALUES (1, 1, 100), (2, 1, 200)"],
    "buoc": [("T2_them_bien_lai", "BEGIN"),
             ("T2_them_bien_lai", "SELECT lo_hien_tai FROM dieu_khien WHERE id = 1"),
             ("T3_dong_lo", "BEGIN"),
             ("T3_dong_lo", "UPDATE dieu_khien SET lo_hien_tai = lo_hien_tai + 1 WHERE id = 1"),
             ("T3_dong_lo", "COMMIT"),
             ("T1_bao_cao", "BEGIN"),
             ("T1_bao_cao", "SELECT lo_hien_tai FROM dieu_khien WHERE id = 1"),
             ("T1_bao_cao", "SELECT sum(so_tien) FROM bien_lai WHERE lo = 1"),
             ("T1_bao_cao", "COMMIT"),
             ("T2_them_bien_lai", "INSERT INTO bien_lai VALUES (3, 1, 50)"),
             ("T2_them_bien_lai", "COMMIT")],
    "kiem_tra": "SELECT (SELECT lo_hien_tai FROM dieu_khien) AS lo_hien_tai, "
                "(SELECT sum(so_tien) FROM bien_lai WHERE lo = 1) AS tong_lo_1",
}

ket_noi.tao_csdl()
kq = {}
for ten_kb, kb in [("write_skew_bac_si", KB1), ("chi_doc_bao_cao_lo", KB2)]:
    for he, muc in [("pg", "REPEATABLE READ"), ("pg", "SERIALIZABLE"), ("my", "REPEATABLE READ"), ("my", "SERIALIZABLE")]:
        print(f"=== {ten_kb} | {'PostgreSQL' if he == 'pg' else 'MySQL'} {muc}")
        nk, cuoi = chay_kich_ban(he, muc, kb["buoc"], kb["chuan_bi"], kb["kiem_tra"])
        print(f"  trạng thái cuối: {cuoi}")
        kq[f"{ten_kb}|{he}|{muc}"] = {"nhat_ky": nk, "trang_thai_cuoi": cuoi}
json.dump(kq, open(FILE_OUT, "w", encoding="utf8"), ensure_ascii=False, indent=1)
