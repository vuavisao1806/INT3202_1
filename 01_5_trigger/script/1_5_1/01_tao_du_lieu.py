"""Tạo CSDL trglab trên cả hai hệ: bảng don_hang chép từ fnlab_s1.orders (1 triệu đơn, cùng dữ liệu
ở PostgreSQL và MySQL) và bảng nhật ký lich_su_trang_thai. Bảng don_hang không có khóa ngoại để
phép đo chỉ phản ánh chi phí của trigger.  Dùng: python 01_tao_du_lieu.py"""
import subprocess
import sys
import time

import ket_noi

sys.stdout.reconfigure(encoding="utf8")

# ---------- PostgreSQL ----------
t0 = time.time()
c = ket_noi.pg("postgres")
cur = c.cursor()
cur.execute("DROP DATABASE IF EXISTS trglab")
cur.execute("CREATE DATABASE trglab")
c.close()
c = ket_noi.pg()
cur = c.cursor()
cur.execute("""
CREATE TABLE don_hang (
  order_id    bigint PRIMARY KEY,
  customer_id integer NOT NULL,
  order_date  timestamp NOT NULL,
  status      text NOT NULL
);
CREATE TABLE lich_su_trang_thai (
  id             bigserial PRIMARY KEY,
  order_id       bigint NOT NULL,
  trang_thai_cu  text,
  trang_thai_moi text,
  thoi_diem      timestamptz NOT NULL DEFAULT now()
);""")
c.close()
# Chép dữ liệu bên trong container: COPY ra từ fnlab_s1 rồi COPY vào trglab
subprocess.run(["docker", "exec", "hqtcsdl-pg16", "sh", "-c",
                "psql -U postgres -d fnlab_s1 -c 'COPY orders TO STDOUT' | "
                "psql -U postgres -d trglab -c 'COPY don_hang FROM STDIN'"], check=True)
c = ket_noi.pg()
cur = c.cursor()
cur.execute("CREATE INDEX ON don_hang (customer_id)")
cur.execute("CREATE INDEX ON don_hang (order_date)")
cur.execute("VACUUM ANALYZE don_hang")
cur.execute("SELECT count(*), pg_size_pretty(pg_total_relation_size('don_hang')) FROM don_hang")
print("PG don_hang:", cur.fetchone(), f"{time.time() - t0:.0f} s")
c.close()

# ---------- MySQL ----------
t0 = time.time()
m = ket_noi.mysql(None)
cur = m.cursor()
cur.execute("DROP DATABASE IF EXISTS trglab")
cur.execute("CREATE DATABASE trglab")
cur.execute("USE trglab")
cur.execute("CREATE TABLE don_hang LIKE fnlab_s1.orders")  # chép khóa chính và chỉ mục, không chép khóa ngoại
cur.execute("INSERT INTO don_hang SELECT * FROM fnlab_s1.orders")
cur.execute("""
CREATE TABLE lich_su_trang_thai (
  id             bigint AUTO_INCREMENT PRIMARY KEY,
  order_id       bigint NOT NULL,
  trang_thai_cu  varchar(20),
  trang_thai_moi varchar(20),
  thoi_diem      datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
)""")
cur.execute("ANALYZE TABLE don_hang")
cur.fetchall()
cur.execute("SELECT count(*) FROM don_hang")
print("MySQL don_hang:", cur.fetchone(), f"{time.time() - t0:.0f} s")
m.close()
