#!/usr/bin/env python3
"""
DBT-2++ tự triển khai theo Ports & Grittner (2012), §8.2.

TPC-C (giản lược như DBT-2) + giao dịch Credit Check của TPC-C++ (Cahill 2009, §5.3.2,
Hình 5.1). Thay đổi so với TPC-C chuẩn, theo đúng mô tả của hai tài liệu:
  - Credit Check chạy với tần suất bằng Delivery (Cahill §5.3.4).
  - Bỏ cập nhật w_ytd (Ports §8.2: "omitting the warehouse year-to-date totals").
  - Cache dữ liệu chỉ đọc ở client: w_tax và bảng item (Ports §8.2; Cahill §5.3.1).
  - Không ghi bảng history (Cahill §5.3.1), không think time, không mô phỏng terminal.
  - Báo cáo tổng throughput mọi loại giao dịch (Cahill §5.3.1), không phải tpmC.
Tỉ lệ giao dịch chỉ đọc (Order Status + Stock Level) được thay đổi, các loại còn lại
giữ nguyên tỉ lệ với nhau (Ports §8.2).

Ba lệnh:
    dbt2pp.py load --engine pg|my [--warehouses 10]    tạo tpcc_base (một lần)
    dbt2pp.py run  CONFIG... [--ro-fractions ...]       mỗi lượt: chép tpcc_base -> tpcc_run, đo
    dbt2pp.py drop --engine pg|my                       xóa tpcc_base / tpcc_run (giải phóng RAM)
"""
import argparse
import csv
import json
import multiprocessing as mp
import os
import random
import statistics
import sys
import threading
import time
from array import array
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "02_2_1_sibench", "script"))
from sibench import (PgLockSampler, classify, lat_stats,  # noqa: E402
                     mysql_lock_counters, server_storage)

# ---------------------------------------------------------------------------
# Cấu hình
# ---------------------------------------------------------------------------
CONFIGS = {
    "pg-si": dict(engine="pg", label="PostgreSQL REPEATABLE READ (SI)",
                  iso="REPEATABLE READ", ro_decl=True, baseline="pg-si"),
    "pg-ssi": dict(engine="pg", label="PostgreSQL SERIALIZABLE (SSI), giao dịch chỉ đọc khai báo READ ONLY",
                   iso="SERIALIZABLE", ro_decl=True, baseline="pg-si"),
    "pg-ssi-noro": dict(engine="pg", label="PostgreSQL SERIALIZABLE (SSI), KHÔNG khai báo READ ONLY",
                        iso="SERIALIZABLE", ro_decl=False, baseline="pg-si"),
    "my-rr": dict(engine="my", label="MySQL/InnoDB REPEATABLE READ (mốc của InnoDB, không serializable)",
                  iso="REPEATABLE READ", ro_decl=True, baseline="my-rr"),
    "my-ser": dict(engine="my", label="MySQL/InnoDB SERIALIZABLE (START TRANSACTION, SELECT thành FOR SHARE)",
                   iso="SERIALIZABLE", ro_decl=True, baseline="my-rr"),
}
TXN_TYPES = ["NO", "PAY", "CC", "DLVY", "OS", "SL"]
READ_ONLY = {"OS", "SL"}
# TPC-C chuẩn 45/43/4/4/4 + Credit Check cùng tần suất Delivery (Cahill §5.3.4).
BASE_WEIGHTS = {"NO": 45, "PAY": 43, "CC": 4, "DLVY": 4, "OS": 4, "SL": 4}
STD_RO = (BASE_WEIGHTS["OS"] + BASE_WEIGHTS["SL"]) / sum(BASE_WEIGHTS.values())   # 8/104 ≈ 7,7 %

DIST_PER_W, CUST_PER_D, ORDERS_PER_D, ITEMS = 10, 3000, 3000, 100_000
FIRST_NEW_ORDER = 2101
C_LAST_LOAD, C_LAST_RUN, C_ID_RUN, C_ITEM_RUN = 157, 223, 259, 7911
SYLLABLES = ["BAR", "OUGHT", "ABLE", "PRI", "PRES", "ESE", "ANTI", "CALLY", "ATION", "EING"]
TABLES = ["warehouse", "district", "customer", "orders", "new_order", "order_line", "item", "stock"]

DDL = [
    """CREATE TABLE warehouse (w_id INT NOT NULL, w_name VARCHAR(10), w_street_1 VARCHAR(20),
       w_street_2 VARCHAR(20), w_city VARCHAR(20), w_state CHAR(2), w_zip CHAR(9),
       w_tax DECIMAL(4,4), w_ytd DECIMAL(12,2), PRIMARY KEY (w_id))""",
    """CREATE TABLE district (d_id INT NOT NULL, d_w_id INT NOT NULL, d_name VARCHAR(10),
       d_street_1 VARCHAR(20), d_street_2 VARCHAR(20), d_city VARCHAR(20), d_state CHAR(2),
       d_zip CHAR(9), d_tax DECIMAL(4,4), d_ytd DECIMAL(12,2), d_next_o_id INT,
       PRIMARY KEY (d_w_id, d_id))""",
    """CREATE TABLE customer (c_id INT NOT NULL, c_d_id INT NOT NULL, c_w_id INT NOT NULL,
       c_first VARCHAR(16), c_middle CHAR(2), c_last VARCHAR(16), c_street_1 VARCHAR(20),
       c_street_2 VARCHAR(20), c_city VARCHAR(20), c_state CHAR(2), c_zip CHAR(9),
       c_phone CHAR(16), c_since TIMESTAMP, c_credit CHAR(2), c_credit_lim DECIMAL(12,2),
       c_discount DECIMAL(4,4), c_balance DECIMAL(12,2), c_ytd_payment DECIMAL(12,2),
       c_payment_cnt INT, c_delivery_cnt INT, c_data VARCHAR(500),
       PRIMARY KEY (c_w_id, c_d_id, c_id))""",
    """CREATE TABLE orders (o_id INT NOT NULL, o_d_id INT NOT NULL, o_w_id INT NOT NULL,
       o_c_id INT, o_entry_d TIMESTAMP, o_carrier_id INT, o_ol_cnt INT, o_all_local INT,
       PRIMARY KEY (o_w_id, o_d_id, o_id))""",
    """CREATE TABLE new_order (no_o_id INT NOT NULL, no_d_id INT NOT NULL, no_w_id INT NOT NULL,
       PRIMARY KEY (no_w_id, no_d_id, no_o_id))""",
    """CREATE TABLE order_line (ol_o_id INT NOT NULL, ol_d_id INT NOT NULL, ol_w_id INT NOT NULL,
       ol_number INT NOT NULL, ol_i_id INT, ol_supply_w_id INT, ol_delivery_d TIMESTAMP NULL,
       ol_quantity INT, ol_amount DECIMAL(6,2), ol_dist_info CHAR(24),
       PRIMARY KEY (ol_w_id, ol_d_id, ol_o_id, ol_number))""",
    """CREATE TABLE item (i_id INT NOT NULL, i_im_id INT, i_name VARCHAR(24), i_price DECIMAL(5,2),
       i_data VARCHAR(50), PRIMARY KEY (i_id))""",
    """CREATE TABLE stock (s_i_id INT NOT NULL, s_w_id INT NOT NULL, s_quantity INT,
       s_dist_01 CHAR(24), s_dist_02 CHAR(24), s_dist_03 CHAR(24), s_dist_04 CHAR(24),
       s_dist_05 CHAR(24), s_dist_06 CHAR(24), s_dist_07 CHAR(24), s_dist_08 CHAR(24),
       s_dist_09 CHAR(24), s_dist_10 CHAR(24), s_ytd INT, s_order_cnt INT, s_remote_cnt INT,
       s_data VARCHAR(50), PRIMARY KEY (s_w_id, s_i_id))""",
]
INDEXES = [
    "CREATE INDEX idx_customer_name ON customer (c_w_id, c_d_id, c_last, c_first)",
    "CREATE INDEX idx_orders_customer ON orders (o_w_id, o_d_id, o_c_id, o_id)",
]


# ---------------------------------------------------------------------------
# Kết nối
# ---------------------------------------------------------------------------
def connect(engine, db, dbname, autocommit=True):
    if engine == "pg":
        import psycopg
        return psycopg.connect(f"{db['pg_dsn']} dbname={dbname}", autocommit=autocommit)
    import pymysql
    return pymysql.connect(host=db["my_host"], port=db["my_port"], user=db["my_user"],
                           password=db["my_password"], database=dbname, autocommit=autocommit)


def sibench_db(db, dbname):
    """Dạng tham số kết nối mà các hàm dùng chung từ sibench.py cần."""
    return dict(db, pg_dsn=f"{db['pg_dsn']} dbname={dbname}", my_db=dbname)


# ---------------------------------------------------------------------------
# Sinh dữ liệu (TPC-C §4.3.3, rút gọn)
# ---------------------------------------------------------------------------
ALNUM = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


class Gen:
    def __init__(self, seed):
        self.r = random.Random(seed)
        self.pool = "".join(self.r.choice(ALNUM) for _ in range(1 << 16))

    def astr(self, lo, hi):
        n = self.r.randint(lo, hi)
        i = self.r.randrange(len(self.pool) - n)
        return self.pool[i:i + n]

    def nstr(self, n):
        return "".join(str(self.r.randrange(10)) for _ in range(n))

    def zip(self):
        return self.nstr(4) + "11111"

    def data(self, lo, hi):
        s = self.astr(lo, hi)
        if self.r.random() < 0.10:
            p = self.r.randrange(len(s) - 8 + 1)
            s = s[:p] + "ORIGINAL" + s[p + 8:]
        return s


def nurand(r, a, x, y, c):
    return (((r.randint(0, a) | r.randint(x, y)) + c) % (y - x + 1)) + x


def last_name(num):
    return SYLLABLES[num // 100] + SYLLABLES[(num // 10) % 10] + SYLLABLES[num % 10]


def gen_item(seed):
    g = Gen(seed)
    for i in range(1, ITEMS + 1):
        yield (i, g.r.randint(1, 10000), g.astr(14, 24), round(g.r.uniform(1, 100), 2), g.data(26, 50))


def gen_warehouse_rows(w, seed):
    """Mọi hàng thuộc warehouse w, theo bảng."""
    g = Gen(seed * 1000 + w)
    r = g.r
    now = datetime.now()
    out = {t: [] for t in ("warehouse", "district", "customer", "orders", "new_order",
                           "order_line", "stock")}
    out["warehouse"].append((w, g.astr(6, 10), g.astr(10, 20), g.astr(10, 20), g.astr(10, 20),
                             g.astr(2, 2), g.zip(), round(r.uniform(0, 0.2), 4), 300000.00))
    for i in range(1, ITEMS + 1):
        out["stock"].append((i, w, r.randint(10, 100), *[g.astr(24, 24) for _ in range(10)],
                             0, 0, 0, g.data(26, 50)))
    for d in range(1, DIST_PER_W + 1):
        out["district"].append((d, w, g.astr(6, 10), g.astr(10, 20), g.astr(10, 20),
                                g.astr(10, 20), g.astr(2, 2), g.zip(),
                                round(r.uniform(0, 0.2), 4), 30000.00, ORDERS_PER_D + 1))
        for c in range(1, CUST_PER_D + 1):
            ln = last_name(c - 1 if c <= 1000 else nurand(r, 255, 0, 999, C_LAST_LOAD))
            out["customer"].append((c, d, w, g.astr(8, 16), "OE", ln, g.astr(10, 20),
                                    g.astr(10, 20), g.astr(10, 20), g.astr(2, 2), g.zip(),
                                    g.nstr(16), now, "BC" if r.random() < 0.10 else "GC",
                                    50000.00, round(r.uniform(0, 0.5), 4), -10.00, 10.00,
                                    1, 0, g.astr(300, 500)))
        perm = list(range(1, CUST_PER_D + 1))
        r.shuffle(perm)
        for o in range(1, ORDERS_PER_D + 1):
            delivered = o < FIRST_NEW_ORDER
            ol_cnt = r.randint(5, 15)
            out["orders"].append((o, d, w, perm[o - 1], now,
                                  r.randint(1, 10) if delivered else None, ol_cnt, 1))
            if not delivered:
                out["new_order"].append((o, d, w))
            for n in range(1, ol_cnt + 1):
                out["order_line"].append((o, d, w, n, r.randint(1, ITEMS), w,
                                          now if delivered else None, 5,
                                          0.00 if delivered else round(r.uniform(0.01, 9999.99), 2),
                                          g.astr(24, 24)))
    return out


def insert_rows(engine, conn, table, rows):
    if not rows:
        return
    if engine == "pg":
        with conn.cursor() as cur, cur.copy(f"COPY {table} FROM STDIN") as cp:
            for row in rows:
                cp.write_row(row)
    else:
        ph = ",".join(["%s"] * len(rows[0]))
        with conn.cursor() as cur:
            for i in range(0, len(rows), 2000):
                cur.executemany(f"INSERT INTO {table} VALUES ({ph})", rows[i:i + 2000])
        conn.commit()


def load_warehouse_job(engine, db, w, seed):
    conn = connect(engine, db, "tpcc_base", autocommit=(engine == "pg"))
    if engine == "my":
        with conn.cursor() as cur:
            cur.execute("SET unique_checks = 0")
            cur.execute("SET foreign_key_checks = 0")
    rows = gen_warehouse_rows(w, seed)
    for t, rs in rows.items():
        insert_rows(engine, conn, t, rs)
    conn.close()
    return w, {t: len(rs) for t, rs in rows.items()}


def cmd_load(args, db):
    engine = args.engine
    t0 = time.monotonic()
    admin = connect(engine, db, "postgres" if engine == "pg" else None)
    with admin.cursor() as cur:
        st = server_storage(dict(engine=engine), cur)
        check_storage(st, args)
        if engine == "pg":
            cur.execute("DROP DATABASE IF EXISTS tpcc_run WITH (FORCE)")
            cur.execute("DROP DATABASE IF EXISTS tpcc_base WITH (FORCE)")
            cur.execute("CREATE DATABASE tpcc_base")
        else:
            cur.execute("DROP DATABASE IF EXISTS tpcc_run")
            cur.execute("DROP DATABASE IF EXISTS tpcc_base")
            cur.execute("CREATE DATABASE tpcc_base")
    admin.close()
    conn = connect(engine, db, "tpcc_base")
    with conn.cursor() as cur:
        for ddl in DDL:
            cur.execute(ddl + (" ENGINE=InnoDB" if engine == "my" else ""))
    print(f"[{engine}] nạp item ({ITEMS} hàng)", flush=True)
    insert_rows(engine, conn, "item", list(gen_item(args.seed)))
    conn.close()

    procs = min(args.load_procs, args.warehouses)
    print(f"[{engine}] nạp {args.warehouses} warehouse bằng {procs} process", flush=True)
    ctx = mp.get_context("spawn")
    with ctx.Pool(procs) as pool:
        jobs = [pool.apply_async(load_warehouse_job, (engine, db, w, args.seed))
                for w in range(1, args.warehouses + 1)]
        for j in jobs:
            w, counts = j.get()
            print(f"    warehouse {w}: {counts}", flush=True)

    conn = connect(engine, db, "tpcc_base")
    with conn.cursor() as cur:
        print(f"[{engine}] tạo index phụ, cập nhật thống kê", flush=True)
        for ix in INDEXES:
            cur.execute(ix)
        if engine == "pg":
            cur.execute("VACUUM ANALYZE")
            cur.execute("SELECT pg_size_pretty(pg_database_size('tpcc_base'))")
            size = cur.fetchone()[0]
            cur.execute("CHECKPOINT")
        else:
            for t in TABLES:
                cur.execute(f"ANALYZE TABLE {t}")
                cur.fetchall()
            cur.execute("SELECT ROUND(SUM(data_length + index_length) / 1048576) FROM "
                        "information_schema.tables WHERE table_schema = 'tpcc_base'")
            size = f"{cur.fetchone()[0]} MB"
    conn.close()
    print(f"[{engine}] xong tpcc_base: {args.warehouses} warehouse, {size}, "
          f"{time.monotonic() - t0:.0f} s")


def cmd_drop(args, db):
    admin = connect(args.engine, db, "postgres" if args.engine == "pg" else None)
    with admin.cursor() as cur:
        for name in ("tpcc_run", "tpcc_base"):
            cur.execute(f"DROP DATABASE IF EXISTS {name}" + (" WITH (FORCE)" if args.engine == "pg" else ""))
    admin.close()
    print(f"[{args.engine}] đã xóa tpcc_run, tpcc_base")


def check_storage(st, args):
    if not args.allow_disk and st["fs_type"] != "tmpfs":
        raise SystemExit(f"Data directory {st['data_directory']} nằm trên '{st['fs_type']}', "
                         "không phải tmpfs. Chạy ../sibench/tmpfs_db.sh start, hoặc thêm --allow-disk.")


# ---------------------------------------------------------------------------
# Chép tpcc_base -> tpcc_run trước mỗi lượt (mọi lượt bắt đầu từ cùng một dữ liệu)
# ---------------------------------------------------------------------------
def reset_run_db(engine, db):
    t0 = time.monotonic()
    if engine == "pg":
        admin = connect("pg", db, "postgres")
        with admin.cursor() as cur:
            cur.execute("DROP DATABASE IF EXISTS tpcc_run WITH (FORCE)")
            cur.execute("CREATE DATABASE tpcc_run TEMPLATE tpcc_base STRATEGY FILE_COPY")
        admin.close()
    else:
        admin = connect("my", db, None)
        with admin.cursor() as cur:
            cur.execute("DROP DATABASE IF EXISTS tpcc_run")
            cur.execute("CREATE DATABASE tpcc_run")
            for t in TABLES:
                cur.execute(f"CREATE TABLE tpcc_run.{t} LIKE tpcc_base.{t}")
        admin.close()

        def copy(t):
            c = connect("my", db, "tpcc_run")
            with c.cursor() as cur:
                cur.execute("SET unique_checks = 0")
                cur.execute(f"INSERT INTO {t} SELECT * FROM tpcc_base.{t}")
                cur.execute(f"ANALYZE TABLE {t}")
                cur.fetchall()
            c.close()

        ths = [threading.Thread(target=copy, args=(t,)) for t in TABLES]
        for th in ths:
            th.start()
        for th in ths:
            th.join()
    return round(time.monotonic() - t0, 1)


def read_cache(engine, db):
    conn = connect(engine, db, "tpcc_run")
    with conn.cursor() as cur:
        cur.execute("SELECT i_id, i_price, i_name, i_data FROM item")
        items = {r[0]: (float(r[1]), r[2], r[3]) for r in cur.fetchall()}
        cur.execute("SELECT w_id, w_tax FROM warehouse")
        w_tax = {r[0]: float(r[1]) for r in cur.fetchall()}
    conn.close()
    return items, w_tax


# ---------------------------------------------------------------------------
# Sáu loại giao dịch. Cùng một câu SQL cho cả hai hệ (psycopg và PyMySQL đều dùng %s).
# Đọc rồi cập nhật cùng một hàng thì dùng SELECT ... FOR UPDATE, như DBT-2 và cách viết
# ứng dụng thông thường; riêng Credit Check giữ đúng Hình 5.1 của Cahill (SELECT thường).
# ---------------------------------------------------------------------------
class AppRollback(Exception):
    """New Order có mặt hàng không tồn tại (1 %): ứng dụng chủ động ROLLBACK (TPC-C §2.4.2.3)."""


class Txns:
    def __init__(self, cur, rnd, w_home, n_wh, items, w_tax):
        self.cur, self.r, self.w, self.W, self.items, self.w_tax = cur, rnd, w_home, n_wh, items, w_tax

    def q(self, sql, params=()):
        self.cur.execute(sql, params)

    def one(self, sql, params=()):
        self.cur.execute(sql, params)
        return self.cur.fetchone()

    def all(self, sql, params=()):
        self.cur.execute(sql, params)
        return self.cur.fetchall()

    def other_w(self):
        o = self.r.randint(1, self.W - 1)
        return o if o < self.w else o + 1

    def pick_customer(self, w, d, cols):
        """60 % theo họ (lấy người ở giữa khi sắp theo c_first), 40 % theo c_id."""
        if self.r.randint(1, 100) <= 60:
            ln = last_name(nurand(self.r, 255, 0, 999, C_LAST_RUN))
            rows = self.all(f"SELECT c_id, {cols} FROM customer WHERE c_w_id = %s AND c_d_id = %s "
                            "AND c_last = %s ORDER BY c_first", (w, d, ln))
            return rows[(len(rows) - 1) // 2]
        c = nurand(self.r, 1023, 1, CUST_PER_D, C_ID_RUN)
        return self.one(f"SELECT c_id, {cols} FROM customer WHERE c_w_id = %s AND c_d_id = %s "
                        "AND c_id = %s", (w, d, c))

    # -- New Order --------------------------------------------------------
    def NO(self):
        r, w = self.r, self.w
        d = r.randint(1, DIST_PER_W)
        c = nurand(r, 1023, 1, CUST_PER_D, C_ID_RUN)
        ol_cnt = r.randint(5, 15)
        rbk = r.randint(1, 100) == 1
        lines = []
        for i in range(ol_cnt):
            i_id = ITEMS + 1 if (rbk and i == ol_cnt - 1) else nurand(r, 8191, 1, ITEMS, C_ITEM_RUN)
            sw = w if (self.W == 1 or r.randint(1, 100) > 1) else self.other_w()
            lines.append((sw, i_id, r.randint(1, 10)))
        lines.sort()           # khóa stock theo thứ tự cố định để tránh deadlock giữa các NO
        all_local = int(all(sw == w for sw, _, _ in lines))
        c_discount, _, _ = self.one("SELECT c_discount, c_last, c_credit FROM customer "
                                    "WHERE c_w_id = %s AND c_d_id = %s AND c_id = %s", (w, d, c))
        d_tax, o_id = self.one("SELECT d_tax, d_next_o_id FROM district WHERE d_w_id = %s "
                               "AND d_id = %s FOR UPDATE", (w, d))
        self.q("UPDATE district SET d_next_o_id = d_next_o_id + 1 WHERE d_w_id = %s AND d_id = %s",
               (w, d))
        self.q("INSERT INTO orders (o_id, o_d_id, o_w_id, o_c_id, o_entry_d, o_carrier_id, "
               "o_ol_cnt, o_all_local) VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP, NULL, %s, %s)",
               (o_id, d, w, c, ol_cnt, all_local))
        self.q("INSERT INTO new_order (no_o_id, no_d_id, no_w_id) VALUES (%s, %s, %s)", (o_id, d, w))
        dcol = f"s_dist_{d:02d}"
        total = 0.0
        for n, (sw, i_id, qty) in enumerate(lines, 1):
            it = self.items.get(i_id)
            if it is None:
                raise AppRollback()
            s_qty, dist = self.one(f"SELECT s_quantity, {dcol} FROM stock WHERE s_w_id = %s "
                                   "AND s_i_id = %s FOR UPDATE", (sw, i_id))
            new_q = s_qty - qty if s_qty - qty >= 10 else s_qty - qty + 91
            self.q("UPDATE stock SET s_quantity = %s, s_ytd = s_ytd + %s, s_order_cnt = s_order_cnt + 1, "
                   "s_remote_cnt = s_remote_cnt + %s WHERE s_w_id = %s AND s_i_id = %s",
                   (new_q, qty, int(sw != w), sw, i_id))
            amount = round(qty * it[0], 2)
            total += amount
            self.q("INSERT INTO order_line (ol_o_id, ol_d_id, ol_w_id, ol_number, ol_i_id, "
                   "ol_supply_w_id, ol_delivery_d, ol_quantity, ol_amount, ol_dist_info) "
                   "VALUES (%s, %s, %s, %s, %s, %s, NULL, %s, %s, %s)",
                   (o_id, d, w, n, i_id, sw, qty, amount, dist))
        return total * (1 - float(c_discount)) * (1 + self.w_tax[w] + float(d_tax))

    # -- Payment (bỏ w_ytd theo Ports §8.2; không ghi history) -------------
    def PAY(self):
        r, w = self.r, self.w
        d = r.randint(1, DIST_PER_W)
        if self.W == 1 or r.randint(1, 100) <= 85:
            cw, cd = w, d
        else:
            cw, cd = self.other_w(), r.randint(1, DIST_PER_W)
        h = r.randint(100, 500000) / 100
        self.q("UPDATE district SET d_ytd = d_ytd + %s WHERE d_w_id = %s AND d_id = %s", (h, w, d))
        c = self.pick_customer(cw, cd, "c_first")[0]
        credit, c_data = self.one("SELECT c_credit, c_data FROM customer WHERE c_w_id = %s "
                                  "AND c_d_id = %s AND c_id = %s FOR UPDATE", (cw, cd, c))
        if credit == "BC":
            c_data = f"{c} {cd} {cw} {d} {w} {h:.2f} | {c_data}"[:500]
            self.q("UPDATE customer SET c_balance = c_balance - %s, c_ytd_payment = c_ytd_payment + %s, "
                   "c_payment_cnt = c_payment_cnt + 1, c_data = %s "
                   "WHERE c_w_id = %s AND c_d_id = %s AND c_id = %s", (h, h, c_data, cw, cd, c))
        else:
            self.q("UPDATE customer SET c_balance = c_balance - %s, c_ytd_payment = c_ytd_payment + %s, "
                   "c_payment_cnt = c_payment_cnt + 1 "
                   "WHERE c_w_id = %s AND c_d_id = %s AND c_id = %s", (h, h, cw, cd, c))

    # -- Credit Check (Cahill 2009, Hình 5.1) ------------------------------
    def CC(self):
        r, w = self.r, self.w
        d = r.randint(1, DIST_PER_W)
        c = nurand(r, 1023, 1, CUST_PER_D, C_ID_RUN)
        bal, lim = self.one("SELECT c_balance, c_credit_lim FROM customer "
                            "WHERE c_id = %s AND c_d_id = %s AND c_w_id = %s", (c, d, w))
        (nob,) = self.one("SELECT SUM(ol_amount) FROM order_line, orders, new_order "
                          "WHERE ol_o_id = o_id AND ol_d_id = %s AND ol_w_id = %s "
                          "AND o_d_id = %s AND o_w_id = %s AND o_c_id = %s "
                          "AND no_o_id = o_id AND no_d_id = %s AND no_w_id = %s",
                          (d, w, d, w, c, d, w))
        credit = "BC" if float(bal) + float(nob or 0) > float(lim) else "GC"
        self.q("UPDATE customer SET c_credit = %s WHERE c_id = %s AND c_d_id = %s AND c_w_id = %s",
               (credit, c, d, w))

    # -- Delivery (cả 10 district trong một giao dịch, như DBT-2) ----------
    def DLVY(self):
        w = self.w
        carrier = self.r.randint(1, 10)
        for d in range(1, DIST_PER_W + 1):
            row = self.one("SELECT no_o_id FROM new_order WHERE no_w_id = %s AND no_d_id = %s "
                           "ORDER BY no_o_id LIMIT 1 FOR UPDATE", (w, d))
            if row is None:
                continue
            o = row[0]
            self.q("DELETE FROM new_order WHERE no_w_id = %s AND no_d_id = %s AND no_o_id = %s", (w, d, o))
            (c,) = self.one("SELECT o_c_id FROM orders WHERE o_w_id = %s AND o_d_id = %s "
                            "AND o_id = %s FOR UPDATE", (w, d, o))
            self.q("UPDATE orders SET o_carrier_id = %s WHERE o_w_id = %s AND o_d_id = %s AND o_id = %s",
                   (carrier, w, d, o))
            self.q("UPDATE order_line SET ol_delivery_d = CURRENT_TIMESTAMP "
                   "WHERE ol_w_id = %s AND ol_d_id = %s AND ol_o_id = %s", (w, d, o))
            (amt,) = self.one("SELECT SUM(ol_amount) FROM order_line WHERE ol_w_id = %s "
                              "AND ol_d_id = %s AND ol_o_id = %s", (w, d, o))
            self.q("UPDATE customer SET c_balance = c_balance + %s, c_delivery_cnt = c_delivery_cnt + 1 "
                   "WHERE c_w_id = %s AND c_d_id = %s AND c_id = %s", (amt or 0, w, d, c))

    # -- Order Status (chỉ đọc) -------------------------------------------
    def OS(self):
        w = self.w
        d = self.r.randint(1, DIST_PER_W)
        c = self.pick_customer(w, d, "c_balance, c_first, c_middle, c_last")[0]
        row = self.one("SELECT o_id, o_entry_d, o_carrier_id FROM orders WHERE o_w_id = %s "
                       "AND o_d_id = %s AND o_c_id = %s ORDER BY o_id DESC LIMIT 1", (w, d, c))
        if row:
            self.all("SELECT ol_i_id, ol_supply_w_id, ol_quantity, ol_amount, ol_delivery_d "
                     "FROM order_line WHERE ol_w_id = %s AND ol_d_id = %s AND ol_o_id = %s",
                     (w, d, row[0]))

    # -- Stock Level (chỉ đọc) --------------------------------------------
    def SL(self):
        w = self.w
        d = self.r.randint(1, DIST_PER_W)
        threshold = self.r.randint(10, 20)
        (nxt,) = self.one("SELECT d_next_o_id FROM district WHERE d_w_id = %s AND d_id = %s", (w, d))
        self.one("SELECT COUNT(DISTINCT s_i_id) FROM order_line, stock "
                 "WHERE ol_w_id = %s AND ol_d_id = %s AND ol_o_id >= %s AND ol_o_id < %s "
                 "AND s_w_id = %s AND s_i_id = ol_i_id AND s_quantity < %s",
                 (w, d, nxt - 20, nxt, w, threshold))


def mix_for(ro_fraction):
    """Trọng số theo tỉ lệ chỉ đọc f: OS, SL chia đều f; bốn loại cập nhật chia (1 - f)
    theo đúng tỉ lệ 45:43:4:4 của chúng."""
    upd = {t: v for t, v in BASE_WEIGHTS.items() if t not in READ_ONLY}
    ro = {t: v for t, v in BASE_WEIGHTS.items() if t in READ_ONLY}
    su, sr = sum(upd.values()), sum(ro.values())
    w = {t: (1 - ro_fraction) * v / su for t, v in upd.items()}
    w.update({t: ro_fraction * v / sr for t, v in ro.items()})
    return w


# ---------------------------------------------------------------------------
# Worker
# ---------------------------------------------------------------------------
def worker_main(wid, cfg, db, n_wh, mix, items, w_tax, max_retries, lock_wait_timeout, allow_seqscan, seed,
                barrier_ready, barrier_go, times, out_q):
    engine = cfg["engine"]
    conn = connect(engine, db, "tpcc_run")
    cur = conn.cursor()
    if engine == "my":
        cur.execute(f"SET SESSION TRANSACTION ISOLATION LEVEL {cfg['iso']}")
        cur.execute("SET SESSION innodb_lock_wait_timeout = %d" % lock_wait_timeout)
    elif not allow_seqscan:
        # district chỉ có 10*W hàng (1 trang) nên planner chọn Seq Scan cho cả câu tra theo khóa
        # chính -> SIReadLock cấp relation -> mọi New Order/Payment "xung đột" với nhau dù khác
        # warehouse (đo thử: ~40 % abort). InnoDB luôn tra theo PRIMARY KEY; ép PG làm giống vậy.
        cur.execute("SET enable_seqscan = off")
    rnd = random.Random(seed * 100_003 + wid)
    w_home = wid % n_wh + 1                           # mỗi worker một warehouse "nhà" (TPC-C)
    tx = Txns(cur, rnd, w_home, n_wh, items, w_tax)
    types = list(mix)
    weights = [mix[t] for t in types]

    def begin(ro):
        ro_sql = " READ ONLY" if (ro and cfg["ro_decl"]) else ""
        if engine == "pg":
            cur.execute(f"BEGIN ISOLATION LEVEL {cfg['iso']}{ro_sql}")
        else:
            cur.execute(f"START TRANSACTION{ro_sql}")

    def rollback():
        try:
            cur.execute("ROLLBACK")
        except Exception:  # noqa: BLE001
            pass

    st = {t: dict(lat=array("d"), aborts={}, attempts=0, retried=0, failed=0, app_rollback=0)
          for t in TXN_TYPES}
    other_errors = {}
    barrier_ready.wait()
    barrier_go.wait()
    t_start, t_end = times[0], times[1]

    while True:
        t0 = time.monotonic()
        if t0 >= t_end:
            break
        typ = rnd.choices(types, weights)[0]
        state = rnd.getstate()        # lần retry dùng lại đúng tham số của lần thử đầu
        causes, ok, app_rb, attempts = [], False, False, 0
        for _ in range(max_retries + 1):
            rnd.setstate(state)
            attempts += 1
            try:
                begin(typ in READ_ONLY)
                getattr(tx, typ)()
                cur.execute("COMMIT")
                ok = True
                break
            except AppRollback:
                rollback()
                ok = app_rb = True
                break
            except Exception as e:  # noqa: BLE001
                cause = classify(e)
                rollback()
                if cause is None:
                    name = f"{typ} {type(e).__name__}: {str(e).strip().splitlines()[0][:90]}"
                    other_errors[name] = other_errors.get(name, 0) + 1
                    break
                causes.append(cause)
                if time.monotonic() >= t_end:
                    break
        t1 = time.monotonic()
        if t0 >= t_start and t1 <= t_end:
            s = st[typ]
            s["attempts"] += attempts
            for c in causes:
                s["aborts"][c] = s["aborts"].get(c, 0) + 1
            if ok:
                s["lat"].append((t1 - t0) * 1000.0)
                s["app_rollback"] += app_rb
                s["retried"] += bool(causes)
            else:
                s["failed"] += 1
    conn.close()
    for s in st.values():
        s["lat"] = s["lat"].tobytes()
    out_q.put(dict(wid=wid, st=st, other_errors=other_errors))


def cpu_times():
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    idle = v[3] + v[4]
    return sum(v), idle


# ---------------------------------------------------------------------------
# Một lượt chạy
# ---------------------------------------------------------------------------
def run_one(name, ro_label, ro_fraction, workers, rep, args, db, n_wh):
    cfg = CONFIGS[name]
    engine = cfg["engine"]
    reset_s = reset_run_db(engine, db)
    items, w_tax = read_cache(engine, db)
    mix = mix_for(ro_fraction)
    sdb = sibench_db(db, "tpcc_run")

    ctx = mp.get_context("spawn")
    barrier_ready, barrier_go = ctx.Barrier(workers + 1), ctx.Barrier(workers + 1)
    times = ctx.Array("d", 2)
    out_q = ctx.Queue()
    procs = [ctx.Process(target=worker_main,
                         args=(w, cfg, db, n_wh, mix, items, w_tax, args.max_retries,
                               args.lock_wait_timeout, args.pg_allow_seqscan, args.seed + rep,
                               barrier_ready, barrier_go, times, out_q))
             for w in range(workers)]
    for p in procs:
        p.start()
    barrier_ready.wait(timeout=120)
    t_start = time.monotonic() + args.warmup
    t_end = t_start + args.duration
    times[0], times[1] = t_start, t_end
    barrier_go.wait(timeout=60)

    sampler = None
    if engine == "pg":
        sampler = PgLockSampler(sdb, args.pg_sample_ms / 1000, t_start, t_end)
        sampler.start()
    time.sleep(max(0.0, t_start - time.monotonic()))
    cpu0 = cpu_times()
    before = mysql_lock_counters(sdb) if engine == "my" else None
    time.sleep(max(0.0, t_end - time.monotonic()))
    cpu1 = cpu_times()
    after = mysql_lock_counters(sdb) if engine == "my" else None

    results = [out_q.get(timeout=args.duration + args.warmup + args.lock_wait_timeout + 180)
               for _ in procs]
    for p in procs:
        p.join()
    if sampler:
        sampler.join()
        lock = sampler.result()
    else:
        lock = dict(source="SHOW GLOBAL STATUS (server-wide delta)",
                    count=after["Innodb_row_lock_waits"] - before["Innodb_row_lock_waits"],
                    time_ms=after["Innodb_row_lock_time"] - before["Innodb_row_lock_time"])

    per = {}
    all_lat = []
    other = {}
    for t in TXN_TYPES:
        lat = array("d")
        agg = dict(aborts={}, attempts=0, retried=0, failed=0, app_rollback=0)
        for r in results:
            s = r["st"][t]
            a = array("d")
            a.frombytes(s["lat"])
            lat.extend(a)
            for k in ("attempts", "retried", "failed", "app_rollback"):
                agg[k] += s[k]
            for c, n in s["aborts"].items():
                agg["aborts"][c] = agg["aborts"].get(c, 0) + n
        all_lat.extend(lat)
        per[t] = dict(completed=len(lat), latency_ms=lat_stats(lat), **agg)
    for r in results:
        for e, n in r["other_errors"].items():
            other[e] = other.get(e, 0) + n

    completed = sum(p["completed"] for p in per.values())
    attempts = sum(p["attempts"] for p in per.values())
    aborts_by_cause = {}
    for p in per.values():
        for c, n in p["aborts"].items():
            aborts_by_cause[c] = aborts_by_cause.get(c, 0) + n
    aborted = sum(aborts_by_cause.values())
    tot, idle = cpu1[0] - cpu0[0], cpu1[1] - cpu0[1]
    return dict(
        config=name, label=cfg["label"], engine=engine, ro_label=ro_label,
        pg_enable_seqscan=(args.pg_allow_seqscan if engine == "pg" else None),
        ro_fraction=round(ro_fraction, 4), workers=workers, rep=rep, warehouses=n_wh,
        warmup_s=args.warmup, duration_s=args.duration, reset_s=reset_s,
        mix={t: round(v, 4) for t, v in mix.items()},
        completed=completed, completed_tps=round(completed / args.duration, 2),
        attempts=attempts, aborted_attempts=aborted, aborts_by_cause=aborts_by_cause,
        abort_rate_pct=round(100 * aborted / attempts, 4) if attempts else None,
        requests_failed=sum(p["failed"] for p in per.values()),
        requests_retried=sum(p["retried"] for p in per.values()),
        latency_all_ms=lat_stats(all_lat), per_type=per, other_errors=other,
        lock_waits=lock, cpu_busy_pct=round(100 * (tot - idle) / tot, 1) if tot else None,
    )


def parse_ro(s):
    out = []
    for x in s.split(","):
        x = x.strip()
        if x == "std":
            out.append(("std", STD_RO))
        else:
            out.append((x, float(x) / 100))
    return out


def cmd_run(args, db):
    bad = [c for c in args.configs if c not in CONFIGS]
    if bad:
        raise SystemExit(f"cấu hình không tồn tại: {bad}")
    ros = parse_ro(args.ro_fractions)
    workers = [int(x) for x in args.workers.split(",")]
    n_wh, versions, storage = {}, {}, {}
    for eng in sorted({CONFIGS[c]["engine"] for c in args.configs}):
        conn = connect(eng, db, "tpcc_base")
        with conn.cursor() as cur:
            storage[eng] = server_storage(dict(engine=eng), cur)
            check_storage(storage[eng], args)
            cur.execute("SELECT COUNT(*) FROM warehouse")
            n_wh[eng] = cur.fetchone()[0]
            cur.execute("SHOW server_version" if eng == "pg" else "SELECT VERSION()")
            versions[eng] = cur.fetchone()[0]
            if eng == "pg":
                cur.execute("SELECT name, setting FROM pg_settings WHERE name IN "
                            "('max_pred_locks_per_transaction', 'max_pred_locks_per_relation', "
                            "'max_pred_locks_per_page')")
                storage[eng]["settings"].update(dict(cur.fetchall()))
        conn.close()

    out_dir = os.path.join(args.out, datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    n_runs = len(args.configs) * len(ros) * len(workers) * args.reps
    est_h = sum((args.warmup + args.duration + (8 if CONFIGS[c]["engine"] == "pg" else 45))
                for c in args.configs) * len(ros) * len(workers) * args.reps / 3600
    print(f"{n_runs} lượt chạy, ước tính ~{est_h:.1f} giờ. Kết quả: {out_dir}", flush=True)
    meta = {k: v for k, v in vars(args).items() if k not in ("my_password", "func")}
    with open(os.path.join(out_dir, "meta.json"), "w") as f:
        json.dump(dict(started=datetime.now().isoformat(), warehouses=n_wh, versions=versions,
                       storage=storage, std_ro_fraction=STD_RO, base_weights=BASE_WEIGHTS, **meta),
                  f, indent=2, ensure_ascii=False, default=str)

    runs, runs_path = [], os.path.join(out_dir, "runs.jsonl")
    for name in args.configs:
        for ro_label, ro in ros:
            for w in workers:
                for rep in range(args.reps):
                    print(f"  ▶ {name} RO={ro_label}% workers={w} rep={rep + 1}/{args.reps}", flush=True)
                    try:
                        r = run_one(name, ro_label, ro, w, rep, args, db, n_wh[CONFIGS[name]["engine"]])
                    except Exception as e:  # noqa: BLE001
                        print(f"    ! lỗi: {type(e).__name__}: {e}", flush=True)
                        continue
                    runs.append(r)
                    with open(runs_path, "a") as f:
                        f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    p95 = {t: r["per_type"][t]["latency_ms"]["p95"] for t in TXN_TYPES}
                    print(f"    TPS={r['completed_tps']:.1f} abort={r['abort_rate_pct']}% "
                          f"{r['aborts_by_cause'] or ''} failed={r['requests_failed']} "
                          f"lock_waits={r['lock_waits']['count']} cpu={r['cpu_busy_pct']}% "
                          f"p95={p95} reset={r['reset_s']}s"
                          + (f" other_errors={r['other_errors']}" if r["other_errors"] else ""),
                          flush=True)
    write_summary(runs, out_dir)


def write_summary(runs, out_dir):
    def med(vals):
        vals = [v for v in vals if v is not None]
        return round(statistics.median(vals), 3) if vals else None

    groups = {}
    for r in runs:
        groups.setdefault((r["config"], r["ro_label"], r["workers"]), []).append(r)
    base_tps = {k: med([r["completed_tps"] for r in rs]) for k, rs in groups.items()}
    header = (["config", "ro_pct", "workers", "reps", "tps", "tps_min", "tps_max",
               "norm_own_baseline", "norm_pg_si", "abort_rate_pct", "ser_fail_causes",
               "requests_failed", "lock_wait_count", "lock_wait_time_ms", "cpu_busy_pct", "p95_all_ms"]
              + [f"p95_{t}_ms" for t in TXN_TYPES])
    table = []
    for (c, ro, w), rs in groups.items():
        tps = med([r["completed_tps"] for r in rs])
        own = base_tps.get((CONFIGS[c]["baseline"], ro, w))
        pgsi = base_tps.get(("pg-si", ro, w))
        causes = {}
        for r in rs:
            for k, n in r["aborts_by_cause"].items():
                causes[k] = causes.get(k, 0) + n
        table.append([c, ro, w, len(rs), tps,
                      min(r["completed_tps"] for r in rs), max(r["completed_tps"] for r in rs),
                      round(tps / own, 3) if own else None, round(tps / pgsi, 3) if pgsi else None,
                      med([r["abort_rate_pct"] for r in rs]),
                      ";".join(f"{k}={v}" for k, v in sorted(causes.items())),
                      med([r["requests_failed"] for r in rs]),
                      med([r["lock_waits"]["count"] for r in rs]),
                      med([r["lock_waits"]["time_ms"] for r in rs]),
                      med([r["cpu_busy_pct"] for r in rs]),
                      med([r["latency_all_ms"]["p95"] for r in rs])]
                     + [med([r["per_type"][t]["latency_ms"]["p95"] for r in rs]) for t in TXN_TYPES])
    with open(os.path.join(out_dir, "summary.csv"), "w", newline="") as f:
        csv.writer(f).writerows([header] + table)
    print("\n=== Tóm tắt (trung vị qua các lần lặp) ===")
    print(" | ".join(header))
    for row in table:
        print(" | ".join(str(x) for x in row))


# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pg-dsn", default=os.environ.get("PG_DSN", "host=127.0.0.1 port=5433 user=postgres"),
                   help="DSN PostgreSQL KHÔNG kèm dbname (mặc định: instance tmpfs)")
    p.add_argument("--my-host", default="127.0.0.1")
    p.add_argument("--my-port", type=int, default=3307)
    p.add_argument("--my-user", default="ssi")
    p.add_argument("--my-password", default=os.environ.get("MYSQL_PWD", ""))
    p.add_argument("--allow-disk", action="store_true", help="cho phép server không nằm trên tmpfs")
    p.add_argument("--seed", type=int, default=42)
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("load", help="tạo tpcc_base")
    pl.add_argument("--engine", choices=["pg", "my"], required=True)
    pl.add_argument("--warehouses", type=int, default=10)
    pl.add_argument("--load-procs", type=int, default=min(10, os.cpu_count() or 4))
    pl.set_defaults(func=cmd_load)

    pd = sub.add_parser("drop", help="xóa tpcc_base và tpcc_run")
    pd.add_argument("--engine", choices=["pg", "my"], required=True)
    pd.set_defaults(func=cmd_drop)

    pr = sub.add_parser("run", help="chạy đo")
    pr.add_argument("configs", nargs="+", help=f"một hoặc nhiều: {', '.join(CONFIGS)}")
    pr.add_argument("--ro-fractions", default="0,std,20,40,60,80,100",
                    help="phần trăm giao dịch chỉ đọc; 'std' = mix TPC-C++ chuẩn (8/104 ≈ 7,7 %%)")
    pr.add_argument("--workers", default="4",
                    help="số worker đồng thời (có thể là danh sách). Mặc định 4 như Ports §8.2 (in-memory); "
                         "máy i5-12500H chỉ có 4 nhân P, quá 4 worker thì client + backend tràn sang nhân E")
    pr.add_argument("--warmup", type=float, default=15)
    pr.add_argument("--duration", type=float, default=60)
    pr.add_argument("--reps", type=int, default=3)
    pr.add_argument("--max-retries", type=int, default=10)
    pr.add_argument("--lock-wait-timeout", type=int, default=50)
    pr.add_argument("--pg-sample-ms", type=float, default=10)
    pr.add_argument("--pg-allow-seqscan", action="store_true",
                    help="KHÔNG đặt enable_seqscan=off cho phiên PG (tái hiện abort do SIReadLock cấp relation)")
    pr.add_argument("--quick", action="store_true", help="warmup 2 s, đo 10 s, 1 lần lặp")
    pr.add_argument("--out", default="results")
    pr.set_defaults(func=cmd_run)

    args = p.parse_args()
    if getattr(args, "quick", False):
        args.warmup, args.duration, args.reps = 2, 10, 1
    db = dict(pg_dsn=args.pg_dsn, my_host=args.my_host, my_port=args.my_port,
              my_user=args.my_user, my_password=args.my_password)
    args.func(args, db)


if __name__ == "__main__":
    sys.exit(main())
