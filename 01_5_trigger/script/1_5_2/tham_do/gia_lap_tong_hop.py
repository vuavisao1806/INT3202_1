"""Thăm dò: trigger cập nhật bảng tổng hợp (đếm số lần sửa theo nhóm) thay vì ghi nhật ký từng dòng.
Bảng upd giống bài Cybertec (UNLOGGED, 100.000 dòng); bảng tong_hop có SO_NHOM dòng (nhom = id % SO_NHOM).
Mức dòng: mỗi dòng bị sửa chạy một câu UPDATE tong_hop (+1). Mức câu lệnh: một câu UPDATE gộp theo nhóm
từ transition table. Đo như do_152_gia_lap.py. Dùng: python gia_lap_tong_hop.py [N] [so_nhom] [so_dong]"""
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "1_5_1"))
import ket_noi  # noqa: E402

sys.stdout.reconfigure(encoding="utf8", line_buffering=True)
N = int(sys.argv[1]) if len(sys.argv) > 1 else 10
SO_NHOM = int(sys.argv[2]) if len(sys.argv) > 2 else 100
SO_DONG = int(sys.argv[3]) if len(sys.argv) > 3 else 100000
FILE_OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"tong_hop_{SO_DONG}_nhom{SO_NHOM}.json")

DON = """
DROP TRIGGER IF EXISTS th_row ON upd; DROP TRIGGER IF EXISTS th_stmt ON upd;
DROP FUNCTION IF EXISTS th_row(); DROP FUNCTION IF EXISTS th_stmt();
"""
CACH = {
    "khong": DON,
    "muc_dong": DON + f"""
CREATE FUNCTION th_row() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE tong_hop SET so_lan = so_lan + 1 WHERE nhom = NEW.id % {SO_NHOM};
  RETURN NULL;
END $$;
CREATE TRIGGER th_row AFTER UPDATE ON upd FOR EACH ROW EXECUTE FUNCTION th_row();
""",
    "muc_cau_lenh": DON + f"""
CREATE FUNCTION th_stmt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE tong_hop t SET so_lan = t.so_lan + m.n
  FROM (SELECT id % {SO_NHOM} AS nhom, count(*) AS n FROM newrows GROUP BY 1) m
  WHERE t.nhom = m.nhom;
  RETURN NULL;
END $$;
CREATE TRIGGER th_stmt AFTER UPDATE ON upd REFERENCING NEW TABLE AS newrows
FOR EACH STATEMENT EXECUTE FUNCTION th_stmt();
""",
}

conn = ket_noi.pg("cyberlab")
cur = conn.cursor()
cur.execute("SELECT version()")
phien_ban = cur.fetchone()[0]
print("###", phien_ban, "|", SO_DONG, "dòng,", SO_NHOM, "nhóm, N =", N)
cur.execute("""
DROP TABLE IF EXISTS upd, log, tong_hop;
CREATE UNLOGGED TABLE upd (id integer NOT NULL, val text NOT NULL) WITH (autovacuum_enabled = off);
CREATE UNLOGGED TABLE tong_hop (nhom integer PRIMARY KEY, so_lan bigint NOT NULL)
  WITH (autovacuum_enabled = off);
""")


def mot_lan():
    cur.execute("TRUNCATE upd, tong_hop")
    cur.execute(f"INSERT INTO tong_hop SELECT g, 0 FROM generate_series(0, {SO_NHOM - 1}) g")
    cur.execute(f"INSERT INTO upd (id, val) SELECT i, 'text number ' || i FROM generate_series(1, {SO_DONG}) i")
    cur.execute("VACUUM (ANALYZE) upd, tong_hop")
    t0 = time.perf_counter()
    cur.execute("UPDATE upd SET val = val")
    ms = (time.perf_counter() - t0) * 1000
    cur.execute("SELECT coalesce(sum(so_lan), 0) FROM tong_hop")
    return ms, int(cur.fetchone()[0])


ten_cach = list(CACH)
kq = {c: {"ms": []} for c in ten_cach}
for c in ten_cach:
    cur.execute(CACH[c])
    ms, tong = mot_lan()
    print(f"  [nóng] {c}: {ms:.0f} ms, tổng {tong}")
for vong in range(N):
    k = vong % len(ten_cach)
    for c in ten_cach[k:] + ten_cach[:k]:
        cur.execute(CACH[c])
        ms, tong = mot_lan()
        kq[c]["ms"].append(round(ms, 1))
        kq[c]["tong"] = tong
        print(f"  vòng {vong + 1} {c}: {ms:.0f} ms, tổng {tong}")
cur.execute(DON)
conn.close()
goc = statistics.median(kq["khong"]["ms"])
for c in ten_cach:
    m = statistics.median(kq[c]["ms"])
    kq[c]["trung_vi"] = m
    print(f"{c:13s} trung vị {m:9.1f} ms  tăng {100 * (m - goc) / goc:8.1f}%  tổng {kq[c]['tong']}")
json.dump({"N": N, "so_dong": SO_DONG, "so_nhom": SO_NHOM, "phien_ban": phien_ban, "ket_qua": kq},
          open(FILE_OUT, "w", encoding="utf8"), ensure_ascii=False, indent=1)
