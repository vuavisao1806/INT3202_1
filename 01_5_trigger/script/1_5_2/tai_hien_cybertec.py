"""Tái hiện thí nghiệm của Laurenz Albe (Cybertec, 07/2018, "Rules or triggers to log bulk updates?")
trên PostgreSQL 16 (container hqtcsdl-pg16, CSDL cyberlab), chỉ ba cách: không ghi nhật ký, trigger mức
dòng, trigger mức câu lệnh (bỏ rule vì mục 1.5.2 chỉ so hai mức trigger).

Bảng, dữ liệu, hàm trigger và câu UPDATE giữ nguyên như bài. Mỗi lần đo: TRUNCATE hai bảng, nạp lại
n dòng, VACUUM (ANALYZE), rồi bấm giờ riêng câu UPDATE upd SET val = val (autocommit). Bài gốc bấm giờ cả
vòng lặp psql rồi trừ phần không có UPDATE; ở đây bấm giờ thẳng câu UPDATE nên tương đương phần đã trừ.
Thứ tự ba cách xoay vòng qua từng vòng, lấy trung vị.
Dùng: python tai_hien_cybertec.py [N] [so_dong] [unlogged|logged] [file_json]"""
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "1_5_1"))
import ket_noi  # noqa: E402

sys.stdout.reconfigure(encoding="utf8", line_buffering=True)
N = int(sys.argv[1]) if len(sys.argv) > 1 else 20
SO_DONG = int(sys.argv[2]) if len(sys.argv) > 2 else 100000
KIEU = sys.argv[3] if len(sys.argv) > 3 else "unlogged"
FILE_OUT = sys.argv[4] if len(sys.argv) > 4 else f"ket_qua_cybertec_{KIEU}_{SO_DONG}.json"
UNLOGGED = "UNLOGGED" if KIEU == "unlogged" else ""

DON = """
DROP TRIGGER IF EXISTS upd_row_trig ON upd;
DROP FUNCTION IF EXISTS upd_row_trig();
DROP FUNCTION IF EXISTS upd_stmt_trig();
"""
CACH = {
    "khong": DON,
    "muc_dong": DON + """
CREATE FUNCTION upd_row_trig() RETURNS trigger
   LANGUAGE plpgsql AS
$$BEGIN
   INSERT INTO log (id, new_val)
   VALUES (NEW.id, NEW.val);

   RETURN NEW;
END;$$;

CREATE TRIGGER upd_row_trig
   AFTER UPDATE ON upd FOR EACH ROW
   EXECUTE PROCEDURE upd_row_trig();
""",
    "muc_cau_lenh": DON + """
CREATE FUNCTION upd_stmt_trig() RETURNS trigger
   LANGUAGE plpgsql AS
$$BEGIN
   INSERT INTO log (id, new_val)
   SELECT id, val FROM newrows;

   RETURN NEW;
END;$$;

CREATE TRIGGER upd_row_trig AFTER UPDATE ON upd
   REFERENCING NEW TABLE AS newrows FOR EACH STATEMENT
   EXECUTE PROCEDURE upd_stmt_trig();
""",
}
# Đối chứng (bật bằng tham số thứ 5 = noi): trigger mức câu lệnh đọc cả bảng cũ và mới rồi nối theo id,
# giống cách mục 1.5.2 lấy giá trị cũ và mới của cột trạng thái.
if len(sys.argv) > 5 and sys.argv[5] == "noi":
    CACH["muc_cau_lenh_noi"] = DON + """
CREATE FUNCTION upd_stmt_trig() RETURNS trigger
   LANGUAGE plpgsql AS
$$BEGIN
   INSERT INTO log (id, new_val)
   SELECT m.id, m.val FROM newrows m JOIN oldrows c ON c.id = m.id
   WHERE c.val IS DISTINCT FROM m.val OR true;

   RETURN NEW;
END;$$;

CREATE TRIGGER upd_row_trig AFTER UPDATE ON upd
   REFERENCING OLD TABLE AS oldrows NEW TABLE AS newrows FOR EACH STATEMENT
   EXECUTE PROCEDURE upd_stmt_trig();
"""

c0 = ket_noi.pg("postgres")
c0.autocommit = True
c0.cursor().execute("SELECT 1 FROM pg_database WHERE datname = 'cyberlab'")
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
print("###", phien_ban, "|", KIEU, SO_DONG, "dòng, N =", N)
cur.execute(f"""
DROP TABLE IF EXISTS upd, log;
CREATE {UNLOGGED} TABLE upd (
   id  integer NOT NULL,
   val text    NOT NULL
) WITH (autovacuum_enabled = off);
CREATE {UNLOGGED} TABLE log (
   id       integer     NOT NULL,
   log_time timestamptz NOT NULL
            DEFAULT current_timestamp,
   new_val  text        NOT NULL
) WITH (autovacuum_enabled = off);
""")


def mot_lan():
    cur.execute("TRUNCATE upd")
    cur.execute("TRUNCATE log")
    cur.execute(f"INSERT INTO upd (id, val) SELECT i, 'text number ' || i FROM generate_series(1, {SO_DONG}) i")
    cur.execute("VACUUM (ANALYZE) upd")
    t0 = time.perf_counter()
    cur.execute("UPDATE upd SET val = val")
    ms = (time.perf_counter() - t0) * 1000
    cur.execute("SELECT count(*) FROM log")
    return ms, cur.fetchone()[0]


ten_cach = list(CACH)
kq = {c: {"ms": []} for c in ten_cach}
for c in ten_cach:  # làm nóng
    cur.execute(CACH[c])
    ms, n = mot_lan()
    print(f"  [nóng] {c}: {ms:.0f} ms, log {n}")
for vong in range(N):
    k = vong % len(ten_cach)
    for c in ten_cach[k:] + ten_cach[:k]:
        cur.execute(CACH[c])
        ms, n = mot_lan()
        kq[c]["ms"].append(round(ms, 1))
        kq[c]["log"] = n
        print(f"  vòng {vong + 1} {c}: {ms:.0f} ms, log {n}")
cur.execute(DON)
conn.close()

goc = statistics.median(kq["khong"]["ms"])
for c in ten_cach:
    m = statistics.median(kq[c]["ms"])
    kq[c]["trung_vi"] = m
    print(f"{c:13s} trung vị {m:8.1f} ms  tăng {100 * (m - goc) / goc:6.1f}%  log {kq[c]['log']}")
dong, cau = kq["muc_dong"]["ms"], kq["muc_cau_lenh"]["ms"]
print("mức câu lệnh nhanh hơn mức dòng:", sum(a < b for a, b in zip(cau, dong)), "/", N, "vòng")
json.dump({"N": N, "so_dong": SO_DONG, "kieu_bang": KIEU, "phien_ban": phien_ban, "ket_qua": kq},
          open(FILE_OUT, "w", encoding="utf8"), ensure_ascii=False, indent=1)
