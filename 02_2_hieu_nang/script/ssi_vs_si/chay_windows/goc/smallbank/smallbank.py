#!/usr/bin/env python3
"""
SmallBank tự triển khai theo Alomari, Cahill, Fekete, Röhm (ICDE 2008) như mô tả trong
luận án Cahill (2009), §2.8.2–2.8.4 và §5.1.

Lược đồ: account(name PK, custid), savings(custid PK, bal), checking(custid PK, bal).
Năm loại giao dịch, mỗi loại 20 % (Cahill §5.1.1); mọi giao dịch bắt đầu bằng tra
account theo tên để lấy custid:
  BAL(N)      tổng savings + checking                      (chỉ đọc)
  DC(N, V)    checking += V
  TS(N, V)    savings  += V, ROLLBACK nếu kết quả âm
  AMG(N1, N2) chuyển hết tiền của N1 (savings + checking) vào checking của N2
  WC(N, V)    nếu savings + checking < V thì checking -= V + 1 (phạt $1), ngược lại checking -= V
Cấu trúc nguy hiểm của SmallBank (Cahill §2.8.4): BAL -rw-> WC -rw-> TS -rw-> BAL, WC là pivot.
Dưới SI có thể xảy ra bất thường: WC và TS cùng snapshot làm khách hàng bị phạt dù BAL
cho thấy đủ tiền (xem SSI04_*.sql).

Mức tranh chấp thay đổi bằng hotspot: có N_CUST khách hàng; với xác suất 90 % mỗi lần
chọn khách hàng rơi vào H khách hàng "nóng" đầu tiên, còn lại chọn đều trên toàn bảng.
Bảng luôn đủ lớn để mọi câu tra theo khóa chính là Index Scan.

Ba lệnh:
    smallbank.py load --engine pg|my [--customers 100000]   tạo smallbank_base (một lần)
    smallbank.py run  CONFIG... [--hot 10,100,1000,10000,all]
    smallbank.py drop --engine pg|my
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "sibench"))
from sibench import (PgLockSampler, classify, lat_stats,  # noqa: E402
                     mysql_lock_counters, server_storage)

# ---------------------------------------------------------------------------
CONFIGS = {
    "pg-si": dict(engine="pg", label="PostgreSQL REPEATABLE READ (SI)",
                  iso="REPEATABLE READ", ro_decl=True, baseline="pg-si"),
    "pg-ssi": dict(engine="pg", label="PostgreSQL SERIALIZABLE (SSI), BAL khai báo READ ONLY",
                   iso="SERIALIZABLE", ro_decl=True, baseline="pg-si"),
    "pg-ssi-noro": dict(engine="pg", label="PostgreSQL SERIALIZABLE (SSI), KHÔNG khai báo READ ONLY",
                        iso="SERIALIZABLE", ro_decl=False, baseline="pg-si"),
    "my-rr": dict(engine="my", label="MySQL/InnoDB REPEATABLE READ (mốc của InnoDB, không serializable)",
                  iso="REPEATABLE READ", ro_decl=True, baseline="my-rr"),
    "my-ser": dict(engine="my", label="MySQL/InnoDB SERIALIZABLE (START TRANSACTION, SELECT thành FOR SHARE)",
                   iso="SERIALIZABLE", ro_decl=True, baseline="my-rr"),
}
TXN_TYPES = ["BAL", "DC", "TS", "AMG", "WC"]
READ_ONLY = {"BAL"}
HOT_PROB = 0.9
MIN_BAL, MAX_BAL = 10_000, 50_000          # số dư ban đầu (như SmallBank của H-Store/BenchBase)
TABLES = ["account", "savings", "checking"]
DDL = {
    "pg": [
        "CREATE TABLE account (name VARCHAR(64) PRIMARY KEY, custid INT NOT NULL UNIQUE)",
        "CREATE TABLE savings (custid INT PRIMARY KEY, bal NUMERIC(15,2) NOT NULL)",
        "CREATE TABLE checking (custid INT PRIMARY KEY, bal NUMERIC(15,2) NOT NULL)",
    ],
    "my": [
        "CREATE TABLE account (name VARCHAR(64) PRIMARY KEY, custid INT NOT NULL UNIQUE) ENGINE=InnoDB",
        "CREATE TABLE savings (custid INT PRIMARY KEY, bal DECIMAL(15,2) NOT NULL) ENGINE=InnoDB",
        "CREATE TABLE checking (custid INT PRIMARY KEY, bal DECIMAL(15,2) NOT NULL) ENGINE=InnoDB",
    ],
}


def cust_name(i):
    return f"C{i:08d}"


# ---------------------------------------------------------------------------
def connect(engine, db, dbname, autocommit=True):
    if engine == "pg":
        import psycopg
        return psycopg.connect(f"{db['pg_dsn']} dbname={dbname or 'postgres'}", autocommit=autocommit)
    import pymysql
    return pymysql.connect(host=db["my_host"], port=db["my_port"], user=db["my_user"],
                           password=db["my_password"], database=dbname, autocommit=autocommit)


def sibench_db(db, dbname):
    return dict(db, pg_dsn=f"{db['pg_dsn']} dbname={dbname}", my_db=dbname)


def cmd_load(args, db):
    eng, n = args.engine, args.customers
    admin = connect(eng, db, None)
    with admin.cursor() as cur:
        for name in ("smallbank_run", "smallbank_base"):
            cur.execute(f"DROP DATABASE IF EXISTS {name}" + (" WITH (FORCE)" if eng == "pg" else ""))
        cur.execute("CREATE DATABASE smallbank_base")
    admin.close()
    rnd = random.Random(args.seed)
    rows = {
        "account": [(cust_name(i), i) for i in range(1, n + 1)],
        "savings": [(i, rnd.randint(MIN_BAL, MAX_BAL)) for i in range(1, n + 1)],
        "checking": [(i, rnd.randint(MIN_BAL, MAX_BAL)) for i in range(1, n + 1)],
    }
    conn = connect(eng, db, "smallbank_base")
    with conn.cursor() as cur:
        for ddl in DDL[eng]:
            cur.execute(ddl)
        for t, rs in rows.items():
            if eng == "pg":
                with cur.copy(f"COPY {t} FROM STDIN") as cp:
                    for r in rs:
                        cp.write_row(r)
            else:
                ph = ",".join(["%s"] * len(rs[0]))
                for i in range(0, len(rs), 5000):
                    cur.executemany(f"INSERT INTO {t} VALUES ({ph})", rs[i:i + 5000])
        if eng == "pg":
            cur.execute("VACUUM ANALYZE")
            cur.execute("CHECKPOINT")
        else:
            for t in TABLES:
                cur.execute(f"ANALYZE TABLE {t}")
                cur.fetchall()
    conn.close()
    print(f"[{eng}] smallbank_base: {n} khách hàng", flush=True)


def cmd_drop(args, db):
    admin = connect(args.engine, db, None)
    with admin.cursor() as cur:
        for name in ("smallbank_run", "smallbank_base"):
            cur.execute(f"DROP DATABASE IF EXISTS {name}" + (" WITH (FORCE)" if args.engine == "pg" else ""))
    admin.close()
    print(f"[{args.engine}] đã xóa smallbank_run, smallbank_base")


def reset_run_db(engine, db):
    """Mỗi lượt bắt đầu từ cùng một dữ liệu (AMG làm cạn tài khoản nóng theo thời gian)."""
    t0 = time.monotonic()
    if engine == "pg":
        admin = connect("pg", db, None)
        with admin.cursor() as cur:
            cur.execute("DROP DATABASE IF EXISTS smallbank_run WITH (FORCE)")
            cur.execute("CREATE DATABASE smallbank_run TEMPLATE smallbank_base STRATEGY FILE_COPY")
        admin.close()
    else:
        admin = connect("my", db, None)
        with admin.cursor() as cur:
            cur.execute("DROP DATABASE IF EXISTS smallbank_run")
            cur.execute("CREATE DATABASE smallbank_run")
            for t in TABLES:
                cur.execute(f"CREATE TABLE smallbank_run.{t} LIKE smallbank_base.{t}")
        admin.close()

        def copy(t):
            c = connect("my", db, "smallbank_run")
            with c.cursor() as cur:
                cur.execute(f"INSERT INTO {t} SELECT * FROM smallbank_base.{t}")
                cur.execute(f"ANALYZE TABLE {t}")
                cur.fetchall()
            c.close()

        ths = [threading.Thread(target=copy, args=(t,)) for t in TABLES]
        for th in ths:
            th.start()
        for th in ths:
            th.join()
    return round(time.monotonic() - t0, 1)


# ---------------------------------------------------------------------------
# Năm giao dịch. Cùng SQL cho cả hai hệ. Quy ước như ../dbt2pp: đọc rồi cập nhật CÙNG một
# hàng thì dùng SELECT ... FOR UPDATE; hàng chỉ đọc thì SELECT thường. Nhờ vậy WC vẫn đọc
# savings bằng SELECT thường -> cạnh rw WC -> TS (pivot) giữ nguyên như bản gốc.
# ---------------------------------------------------------------------------
class AppRollback(Exception):
    """TS làm savings âm: ứng dụng chủ động ROLLBACK (Cahill §2.8.3)."""


class Txns:
    def __init__(self, cur, rnd, n_cust, hot):
        self.cur, self.rnd, self.n, self.hot = cur, rnd, n_cust, hot

    def pick(self):
        if self.hot < self.n and self.rnd.random() < HOT_PROB:
            return self.rnd.randint(1, self.hot)
        return self.rnd.randint(1, self.n)

    def one(self, sql, params):
        self.cur.execute(sql, params)
        return self.cur.fetchone()

    def custid(self, i):
        return self.one("SELECT custid FROM account WHERE name = %s", (cust_name(i),))[0]

    def BAL(self):
        c = self.custid(self.pick())
        s = self.one("SELECT bal FROM savings WHERE custid = %s", (c,))[0]
        k = self.one("SELECT bal FROM checking WHERE custid = %s", (c,))[0]
        return s + k

    def DC(self):
        c = self.custid(self.pick())
        v = self.rnd.randint(1, 100)
        self.cur.execute("UPDATE checking SET bal = bal + %s WHERE custid = %s", (v, c))

    def TS(self):
        c = self.custid(self.pick())
        v = self.rnd.choice([-1, 1]) * self.rnd.randint(1, 100)
        s = self.one("SELECT bal FROM savings WHERE custid = %s FOR UPDATE", (c,))[0]
        if s + v < 0:
            raise AppRollback
        self.cur.execute("UPDATE savings SET bal = bal + %s WHERE custid = %s", (v, c))

    def AMG(self):
        i1 = self.pick()
        i2 = self.pick()
        while i2 == i1:
            i2 = self.pick()
        c1, c2 = self.custid(i1), self.custid(i2)
        s = self.one("SELECT bal FROM savings WHERE custid = %s FOR UPDATE", (c1,))[0]
        k = self.one("SELECT bal FROM checking WHERE custid = %s FOR UPDATE", (c1,))[0]
        self.cur.execute("UPDATE savings SET bal = 0 WHERE custid = %s", (c1,))
        self.cur.execute("UPDATE checking SET bal = 0 WHERE custid = %s", (c1,))
        self.cur.execute("UPDATE checking SET bal = bal + %s WHERE custid = %s", (s + k, c2))

    def WC(self):
        c = self.custid(self.pick())
        v = self.rnd.randint(1, 100)
        s = self.one("SELECT bal FROM savings WHERE custid = %s", (c,))[0]
        k = self.one("SELECT bal FROM checking WHERE custid = %s FOR UPDATE", (c,))[0]
        amt = v + 1 if s + k < v else v
        self.cur.execute("UPDATE checking SET bal = bal - %s WHERE custid = %s", (amt, c))


# ---------------------------------------------------------------------------
def worker_main(wid, cfg, db, n_cust, hot, max_retries, lock_wait_timeout, pg_deadlock_timeout, seed,
                barrier_ready, barrier_go, times, out_q):
    engine = cfg["engine"]
    conn = connect(engine, db, "smallbank_run")
    cur = conn.cursor()
    if engine == "my":
        cur.execute(f"SET SESSION TRANSACTION ISOLATION LEVEL {cfg['iso']}")
        cur.execute("SET SESSION innodb_lock_wait_timeout = %d" % lock_wait_timeout)
    elif pg_deadlock_timeout:
        # PG chỉ chạy bộ phát hiện deadlock sau khi đã chờ deadlock_timeout (mặc định 1 s);
        # InnoDB (innodb_deadlock_detect=ON) kiểm tra ngay khi bắt đầu chờ. Với hotspot nhỏ,
        # AMG(N1,N2) và AMG(N2,N1) deadlock thường xuyên -> mặc định 1 s làm PG sụp
        # (đo thử hot=10: ~1.900 TPS với 1 s, ~12.200 TPS với 20 ms). Cần quyền superuser.
        cur.execute(f"SET deadlock_timeout = '{pg_deadlock_timeout}'")
    rnd = random.Random(seed * 100_003 + wid)
    tx = Txns(cur, rnd, n_cust, hot)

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
        typ = TXN_TYPES[rnd.randrange(5)]          # 5 loại, mỗi loại 20 %
        state = rnd.getstate()                     # retry dùng lại đúng tham số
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
    # [Windows] không có /proc/stat: dùng psutil (tổng thời gian CPU, thời gian rảnh)
    import psutil
    t = psutil.cpu_times()
    return sum(t), t.idle


def run_one(name, hot_label, hot, workers, rep, args, db, n_cust):
    cfg = CONFIGS[name]
    engine = cfg["engine"]
    reset_s = reset_run_db(engine, db)
    sdb = sibench_db(db, "smallbank_run")
    ctx = mp.get_context("spawn")
    barrier_ready, barrier_go = ctx.Barrier(workers + 1), ctx.Barrier(workers + 1)
    times = ctx.Array("d", 2)
    out_q = ctx.Queue()
    procs = [ctx.Process(target=worker_main,
                         args=(w, cfg, db, n_cust, hot, args.max_retries, args.lock_wait_timeout,
                               args.pg_deadlock_timeout, args.seed + rep, barrier_ready, barrier_go, times, out_q))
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

    per, all_lat, other = {}, [], {}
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
    causes = {}
    for p in per.values():
        for c, n in p["aborts"].items():
            causes[c] = causes.get(c, 0) + n
    aborted = sum(causes.values())
    tot, idle = cpu1[0] - cpu0[0], cpu1[1] - cpu0[1]
    return dict(
        config=name, label=cfg["label"], engine=engine, hot_label=hot_label, hot=hot,
        customers=n_cust, workers=workers,
        pg_deadlock_timeout=(args.pg_deadlock_timeout or "server default") if engine == "pg" else None, rep=rep, warmup_s=args.warmup, duration_s=args.duration,
        reset_s=reset_s, completed=completed, completed_tps=round(completed / args.duration, 2),
        attempts=attempts, aborted_attempts=aborted, aborts_by_cause=causes,
        abort_rate_pct=round(100 * aborted / attempts, 4) if attempts else None,
        requests_failed=sum(p["failed"] for p in per.values()),
        requests_retried=sum(p["retried"] for p in per.values()),
        latency_all_ms=lat_stats(all_lat), per_type=per, other_errors=other,
        lock_waits=lock, cpu_busy_pct=round(100 * (tot - idle) / tot, 1) if tot else None,
    )


def parse_hot(s, n_cust):
    out = []
    for x in s.split(","):
        x = x.strip()
        out.append(("all", n_cust) if x == "all" else (x, min(int(x), n_cust)))
    return out


def cmd_run(args, db):
    bad = [c for c in args.configs if c not in CONFIGS]
    if bad:
        raise SystemExit(f"cấu hình không tồn tại: {bad}")
    workers = [int(x) for x in args.workers.split(",")]
    n_cust, versions, storage = {}, {}, {}
    for eng in sorted({CONFIGS[c]["engine"] for c in args.configs}):
        conn = connect(eng, db, "smallbank_base")
        with conn.cursor() as cur:
            storage[eng] = server_storage(dict(engine=eng), cur)
            if not args.allow_disk and storage[eng]["fs_type"] != "tmpfs":
                raise SystemExit(f"{storage[eng]['data_directory']} không nằm trên tmpfs "
                                 "(chạy ../sibench/tmpfs_db.sh start, hoặc thêm --allow-disk)")
            cur.execute("SELECT COUNT(*) FROM account")
            n_cust[eng] = cur.fetchone()[0]
            cur.execute("SHOW server_version" if eng == "pg" else "SELECT VERSION()")
            versions[eng] = cur.fetchone()[0]
        conn.close()
    if len(set(n_cust.values())) != 1:
        raise SystemExit(f"hai hệ có số khách hàng khác nhau: {n_cust}")
    n = next(iter(n_cust.values()))
    hots = parse_hot(args.hot, n)

    out_dir = os.path.join(args.out, datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    n_runs = len(args.configs) * len(hots) * len(workers) * args.reps
    est_h = n_runs * (args.warmup + args.duration + 6) / 3600
    print(f"{n_runs} lượt chạy, ước tính ~{est_h:.1f} giờ. Kết quả: {out_dir}", flush=True)
    meta = {k: v for k, v in vars(args).items() if k not in ("my_password", "func")}
    with open(os.path.join(out_dir, "meta.json"), "w") as f:
        json.dump(dict(started=datetime.now().isoformat(), customers=n, versions=versions,
                       storage=storage, hot_prob=HOT_PROB, **meta),
                  f, indent=2, ensure_ascii=False, default=str)

    runs, runs_path = [], os.path.join(out_dir, "runs.jsonl")
    for name in args.configs:
        for hot_label, hot in hots:
            for w in workers:
                for rep in range(args.reps):
                    print(f"  ▶ {name} hot={hot_label} workers={w} rep={rep + 1}/{args.reps}", flush=True)
                    try:
                        r = run_one(name, hot_label, hot, w, rep, args, db, n)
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
        groups.setdefault((r["config"], r["hot_label"], r["workers"]), []).append(r)
    base = {k: med([r["completed_tps"] for r in rs]) for k, rs in groups.items()}
    header = (["config", "hot", "workers", "reps", "tps", "tps_min", "tps_max",
               "norm_own_baseline", "vs_pg_ssi", "abort_rate_pct", "abort_causes",
               "requests_failed", "lock_wait_count", "lock_wait_time_ms", "cpu_busy_pct", "p95_all_ms"]
              + [f"p95_{t}_ms" for t in TXN_TYPES])
    table = []
    for (c, h, w), rs in groups.items():
        tps = med([r["completed_tps"] for r in rs])
        own = base.get((CONFIGS[c]["baseline"], h, w))
        ssi = base.get(("pg-ssi", h, w))
        causes = {}
        for r in rs:
            for k, n in r["aborts_by_cause"].items():
                causes[k] = causes.get(k, 0) + n
        table.append([c, h, w, len(rs), tps,
                      min(r["completed_tps"] for r in rs), max(r["completed_tps"] for r in rs),
                      round(tps / own, 3) if own else None, round(tps / ssi, 3) if ssi else None,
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


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pg-dsn", default=os.environ.get("PG_DSN", "host=127.0.0.1 port=5433 user=postgres"),
                   help="DSN PostgreSQL KHÔNG kèm dbname (mặc định: instance tmpfs)")
    p.add_argument("--my-host", default="127.0.0.1")
    p.add_argument("--my-port", type=int, default=3307)
    p.add_argument("--my-user", default="ssi")
    p.add_argument("--my-password", default=os.environ.get("MYSQL_PWD", ""))
    p.add_argument("--allow-disk", action="store_true")
    p.add_argument("--seed", type=int, default=42)
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("load", help="tạo smallbank_base")
    pl.add_argument("--engine", choices=["pg", "my"], required=True)
    pl.add_argument("--customers", type=int, default=100_000)
    pl.set_defaults(func=cmd_load)

    pd = sub.add_parser("drop", help="xóa smallbank_base và smallbank_run")
    pd.add_argument("--engine", choices=["pg", "my"], required=True)
    pd.set_defaults(func=cmd_drop)

    pr = sub.add_parser("run", help="chạy đo")
    pr.add_argument("configs", nargs="+", help=f"một hoặc nhiều: {', '.join(CONFIGS)}")
    pr.add_argument("--hot", default="10,100,1000,10000,all",
                    help="kích thước hotspot (90 %% lượt chọn khách hàng rơi vào đây); 'all' = chọn đều")
    pr.add_argument("--workers", default="4")
    pr.add_argument("--warmup", type=float, default=15)
    pr.add_argument("--duration", type=float, default=60)
    pr.add_argument("--reps", type=int, default=3)
    pr.add_argument("--max-retries", type=int, default=10)
    pr.add_argument("--lock-wait-timeout", type=int, default=50)
    pr.add_argument("--pg-sample-ms", type=float, default=10)
    pr.add_argument("--pg-deadlock-timeout", default="20ms",
                    help="deadlock_timeout cho phiên PG (mặc định 20ms để gần với InnoDB phát hiện deadlock "
                         "ngay; '' = giữ mặc định server 1s)")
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
