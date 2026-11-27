"""Case trigger mức dòng thắng, trên đúng bảng giả lập của bài Cybertec (upd/log, CSDL cyberlab).
Câu UPDATE chạm mọi dòng nhưng chỉ đổi giá trị 1/20 số dòng (id chia hết cho 20); chỉ dòng đổi mới ghi
nhật ký. Trigger mức dòng lọc bằng WHEN; trigger mức câu lệnh phải nối bảng cũ và mới để lọc.
Cách đo như tai_hien_cybertec.py. Dùng: python gia_lap_when.py [N] [so_dong] [unlogged|logged] [file_json]"""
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
FILE_OUT = sys.argv[4] if len(sys.argv) > 4 else f"ket_qua_gia_lap_when_{KIEU}_{SO_DONG}.json"
UNLOGGED = "UNLOGGED" if KIEU == "unlogged" else ""
CAU_UPDATE = "UPDATE upd SET val = CASE WHEN id % 20 = 0 THEN val || ' (sua)' ELSE val END"

DON = """
DROP TRIGGER IF EXISTS upd_row_trig ON upd;
DROP FUNCTION IF EXISTS upd_row_trig();
DROP FUNCTION IF EXISTS upd_stmt_trig();
"""
CACH = {
    "khong": DON,
    "muc_dong": DON + """
CREATE FUNCTION upd_row_trig() RETURNS trigger LANGUAGE plpgsql AS
$$BEGIN
   INSERT INTO log (id, new_val) VALUES (NEW.id, NEW.val);
   RETURN NEW;
END;$$;
CREATE TRIGGER upd_row_trig AFTER UPDATE ON upd FOR EACH ROW
   WHEN (OLD.val IS DISTINCT FROM NEW.val)
   EXECUTE FUNCTION upd_row_trig();
""",
    "muc_cau_lenh": DON + """
CREATE FUNCTION upd_stmt_trig() RETURNS trigger LANGUAGE plpgsql AS
$$BEGIN
   INSERT INTO log (id, new_val)
   SELECT m.id, m.val FROM newrows m JOIN oldrows c ON c.id = m.id
   WHERE c.val IS DISTINCT FROM m.val;
   RETURN NULL;
END;$$;
CREATE TRIGGER upd_row_trig AFTER UPDATE ON upd
   REFERENCING OLD TABLE AS oldrows NEW TABLE AS newrows FOR EACH STATEMENT
   EXECUTE FUNCTION upd_stmt_trig();
""",
}

conn = ket_noi.pg("cyberlab")
conn.autocommit = True
cur = conn.cursor()
cur.execute("SELECT version()")
phien_ban = cur.fetchone()[0]
print("###", phien_ban, "|", KIEU, SO_DONG, "dòng, N =", N)
cur.execute(f"""
DROP TABLE IF EXISTS upd, log;
CREATE {UNLOGGED} TABLE upd (id integer NOT NULL, val text NOT NULL) WITH (autovacuum_enabled = off);
CREATE {UNLOGGED} TABLE log (id integer NOT NULL, log_time timestamptz NOT NULL DEFAULT current_timestamp,
   new_val text NOT NULL) WITH (autovacuum_enabled = off);
""")


def mot_lan():
    cur.execute("TRUNCATE upd")
    cur.execute("TRUNCATE log")
    cur.execute(f"INSERT INTO upd (id, val) SELECT i, 'text number ' || i FROM generate_series(1, {SO_DONG}) i")
    cur.execute("VACUUM (ANALYZE) upd")
    t0 = time.perf_counter()
    cur.execute(CAU_UPDATE)
    ms = (time.perf_counter() - t0) * 1000
    so_dong = cur.rowcount
    cur.execute("SELECT count(*) FROM log")
    return ms, so_dong, cur.fetchone()[0]


ten_cach = list(CACH)
kq = {c: {"ms": []} for c in ten_cach}
for c in ten_cach:  # làm nóng
    cur.execute(CACH[c])
    ms, n, lg = mot_lan()
    print(f"  [nóng] {c}: {ms:.0f} ms, {n} dòng, log {lg}")
for vong in range(N):
    k = vong % len(ten_cach)
    for c in ten_cach[k:] + ten_cach[:k]:
        cur.execute(CACH[c])
        ms, n, lg = mot_lan()
        kq[c]["ms"].append(round(ms, 1))
        kq[c]["so_dong"], kq[c]["log"] = n, lg
        print(f"  vòng {vong + 1} {c}: {ms:.0f} ms, {n} dòng, log {lg}")
cur.execute(DON)
conn.close()

goc = statistics.median(kq["khong"]["ms"])
for c in ten_cach:
    m = statistics.median(kq[c]["ms"])
    kq[c]["trung_vi"] = m
    print(f"{c:13s} trung vị {m:8.1f} ms  tăng {100 * (m - goc) / goc:6.1f}%  log {kq[c]['log']}")
dong, cau = kq["muc_dong"]["ms"], kq["muc_cau_lenh"]["ms"]
print("mức dòng nhanh hơn mức câu lệnh:", sum(a < b for a, b in zip(dong, cau)), "/", N, "vòng")
json.dump({"N": N, "so_dong": SO_DONG, "kieu_bang": KIEU, "cau_update": CAU_UPDATE, "phien_ban": phien_ban,
           "ket_qua": kq}, open(FILE_OUT, "w", encoding="utf8"), ensure_ascii=False, indent=1)
