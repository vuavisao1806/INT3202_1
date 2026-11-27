"""Số liệu của mục 1.5.2 (bản viết lại 23/11/2026): hai case trên bảng giả lập theo bài của Laurenz Albe
(Cybertec, 07/2018, "Rules or triggers to log bulk updates?"), PostgreSQL 16 (container hqtcsdl-pg16,
CSDL cyberlab).

Bảng upd (100.000 dòng) và log giữ nguyên như bài: UNLOGGED, tắt autovacuum.
- Case ghi_moi_dong: ghi nhật ký mọi dòng bị sửa, câu UPDATE upd SET val = val. Hàm trigger giữ như
  bài; chỉ viết EXECUTE FUNCTION thay cho EXECUTE PROCEDURE (hai từ khóa tương đương, PROCEDURE đã cũ)
  và RETURN NULL (giá trị trả về của trigger AFTER bị bỏ qua). Bản giống hệt bài: tai_hien_cybertec.py.
- Case chi_dong_doi: chỉ ghi dòng thực sự đổi giá trị; câu UPDATE chạm mọi dòng nhưng chỉ đổi dòng có
  id chia hết cho 20 (5.000 dòng). Mức dòng lọc bằng WHEN, mức câu lệnh nối bảng cũ và mới để lọc.
Mỗi lần đo: TRUNCATE hai bảng, nạp lại dữ liệu, VACUUM (ANALYZE), rồi bấm giờ riêng câu UPDATE
(autocommit). Làm nóng một lần mỗi cách, đo N vòng, thứ tự ba cách xoay vòng, lấy trung vị.
Dùng: python do_152_gia_lap.py [N] [file_json] [so_dong=100000] [mod=20] [case,...]
(mod: case 2 đổi dòng có id chia hết cho mod; case: chỉ chạy các case này)"""
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "1_5_1"))
import ket_noi  # noqa: E402

sys.stdout.reconfigure(encoding="utf8", line_buffering=True)
N = int(sys.argv[1]) if len(sys.argv) > 1 else 20
FILE_OUT = sys.argv[2] if len(sys.argv) > 2 else "ket_qua_152_gia_lap.json"
SO_DONG = int(sys.argv[3]) if len(sys.argv) > 3 else 100000
MOD = int(sys.argv[4]) if len(sys.argv) > 4 else 20
CHON = sys.argv[5].split(",") if len(sys.argv) > 5 else None

DON = """
DROP TRIGGER IF EXISTS upd_row_trig ON upd;
DROP TRIGGER IF EXISTS upd_stmt_trig ON upd;
DROP FUNCTION IF EXISTS upd_row_trig();
DROP FUNCTION IF EXISTS upd_stmt_trig();
"""
HAM_DONG = """
CREATE FUNCTION upd_row_trig() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO log (id, new_val) VALUES (NEW.id, NEW.val);
  RETURN NULL;
END $$;
"""
CASE = {
    "ghi_moi_dong": {
        "update": "UPDATE upd SET val = val",
        "khong": DON,
        "muc_dong": DON + HAM_DONG + """
CREATE TRIGGER upd_row_trig AFTER UPDATE ON upd
FOR EACH ROW EXECUTE FUNCTION upd_row_trig();
""",
        "muc_cau_lenh": DON + """
CREATE FUNCTION upd_stmt_trig() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO log (id, new_val) SELECT id, val FROM newrows;
  RETURN NULL;
END $$;
CREATE TRIGGER upd_stmt_trig AFTER UPDATE ON upd
REFERENCING NEW TABLE AS newrows
FOR EACH STATEMENT EXECUTE FUNCTION upd_stmt_trig();
""",
    },
    "chi_dong_doi": {
        "update": f"UPDATE upd SET val = CASE WHEN id % {MOD} = 0 THEN upper(val) ELSE val END",
        "khong": DON,
        "muc_dong": DON + HAM_DONG + """
CREATE TRIGGER upd_row_trig AFTER UPDATE ON upd
FOR EACH ROW WHEN (OLD.val IS DISTINCT FROM NEW.val)
EXECUTE FUNCTION upd_row_trig();
""",
        "muc_cau_lenh": DON + """
CREATE FUNCTION upd_stmt_trig() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO log (id, new_val)
  SELECT m.id, m.val FROM newrows m JOIN oldrows c ON c.id = m.id
  WHERE c.val IS DISTINCT FROM m.val;
  RETURN NULL;
END $$;
CREATE TRIGGER upd_stmt_trig AFTER UPDATE ON upd
REFERENCING OLD TABLE AS oldrows NEW TABLE AS newrows
FOR EACH STATEMENT EXECUTE FUNCTION upd_stmt_trig();
""",
    },
}
TEN_CACH = ["khong", "muc_dong", "muc_cau_lenh"]

c0 = ket_noi.pg("postgres")
c0.autocommit = True
cu0 = c0.cursor()
cu0.execute("SELECT 1 FROM pg_database WHERE datname = 'cyberlab'")
if not cu0.fetchone():
    cu0.execute("CREATE DATABASE cyberlab")
c0.close()

conn = ket_noi.pg("cyberlab")
conn.autocommit = True
cur = conn.cursor()
cur.execute("SELECT version()")
phien_ban = cur.fetchone()[0]
print("###", phien_ban, "| N =", N)
cur.execute("""
DROP TABLE IF EXISTS upd, log;
CREATE UNLOGGED TABLE upd (
   id  integer NOT NULL,
   val text    NOT NULL
) WITH (autovacuum_enabled = off);
CREATE UNLOGGED TABLE log (
   id       integer     NOT NULL,
   log_time timestamptz NOT NULL
            DEFAULT current_timestamp,
   new_val  text        NOT NULL
) WITH (autovacuum_enabled = off);
""")


def mot_lan(cau_update):
    cur.execute("TRUNCATE upd")
    cur.execute("TRUNCATE log")
    cur.execute(f"INSERT INTO upd (id, val) SELECT i, 'text number ' || i FROM generate_series(1, {SO_DONG}) i")
    cur.execute("VACUUM (ANALYZE) upd")
    t0 = time.perf_counter()
    cur.execute(cau_update)
    ms = (time.perf_counter() - t0) * 1000
    so_dong = cur.rowcount
    cur.execute("SELECT count(*) FROM log")
    return ms, so_dong, cur.fetchone()[0]


kq = {}
for ten, cs in CASE.items():
    if CHON and ten not in CHON:
        continue
    for c in TEN_CACH:  # làm nóng
        cur.execute(cs[c])
        ms, n, lg = mot_lan(cs["update"])
        print(f"  [nóng] {ten} {c}: {ms:.0f} ms, {n} dòng, log {lg}")
    for vong in range(N):
        k = vong % len(TEN_CACH)
        for c in TEN_CACH[k:] + TEN_CACH[:k]:
            cur.execute(cs[c])
            ms, n, lg = mot_lan(cs["update"])
            r = kq.setdefault(ten, {"update": cs["update"]}).setdefault(c, {"ms": []})
            r["ms"].append(round(ms, 1))
            r["so_dong"], r["log"] = n, lg
            print(f"  {ten} vòng {vong + 1} {c}: {ms:.0f} ms, {n} dòng, log {lg}")
cur.execute(DON)
conn.close()

for ten in kq:
    goc = statistics.median(kq[ten]["khong"]["ms"])
    print(f"=== {ten}: {kq[ten]['update']}")
    for c in TEN_CACH:
        x = kq[ten][c]["ms"]
        m = statistics.median(x)
        kq[ten][c]["trung_vi"] = m
        print(f"{c:13s} trung vị {m:7.1f} ms  tăng {100 * (m - goc) / goc:6.1f}%  min {min(x):6.1f}  max {max(x):6.1f}"
              f"  log {kq[ten][c]['log']}")
    d, s = kq[ten]["muc_dong"]["ms"], kq[ten]["muc_cau_lenh"]["ms"]
    kq[ten]["cau_lenh_nhanh_hon_dong"] = sum(a < b for a, b in zip(s, d))
    kq[ten]["dong_hon_khong"] = sum(a > b for a, b in zip(d, kq[ten]["khong"]["ms"]))
    kq[ten]["cau_lenh_hon_khong"] = sum(a > b for a, b in zip(s, kq[ten]["khong"]["ms"]))
    print("mức câu lệnh nhanh hơn mức dòng:", kq[ten]["cau_lenh_nhanh_hon_dong"], "/", N,
          "| mức dòng chậm hơn không trigger:", kq[ten]["dong_hon_khong"],
          "| mức câu lệnh chậm hơn không trigger:", kq[ten]["cau_lenh_hon_khong"])
json.dump({"N": N, "so_dong": SO_DONG, "mod": MOD, "phien_ban": phien_ban, "ket_qua": kq},
          open(FILE_OUT, "w", encoding="utf8"), ensure_ascii=False, indent=1)
