#!/usr/bin/env python3
"""
SIBench tự triển khai theo Ports & Grittner (2012), §8.1.

Bảng sibench(k INT PRIMARY KEY, v INT) gồm N hàng, không có index trên v.
Mỗi request là đúng MỘT giao dịch, chọn ngẫu nhiên:
    Q (đọc):  SELECT k FROM sibench ORDER BY v, k LIMIT 1     -- quét toàn bảng
    U (ghi):  UPDATE sibench SET v = v + 1 WHERE k = :k       -- k ngẫu nhiên

Bốn cấu hình:
    pg-si       PostgreSQL REPEATABLE READ (SI)    BEGIN ISOLATION LEVEL ... ; stmt ; COMMIT
    pg-ssi      PostgreSQL SERIALIZABLE (SSI)      BEGIN ISOLATION LEVEL ... ; stmt ; COMMIT
    my-ser-ac0  MySQL SERIALIZABLE, autocommit=0   stmt ; COMMIT   (Q thành SELECT ... FOR SHARE)
    my-ser-ac1  MySQL SERIALIZABLE, autocommit=1   stmt            (Q đọc snapshot không khóa)

Chỉ số cho mỗi lượt chạy (chỉ tính request BẮT ĐẦU và KẾT THÚC trong cửa sổ đo):
    committed_tps        số request commit thành công / thời gian đo
                         (một request retry 3 lần rồi commit vẫn tính 1)
    latency p50/p95/p99  riêng Q, riêng U và gộp; đo từ lần thử đầu đến lúc commit
                         thành công, gồm cả thời gian chờ khóa và các lần retry
    abort/retry          số lần thử bị hủy, phân theo nguyên nhân và loại giao dịch;
                         số request phải retry >= 1 lần; số request bỏ cuộc
    lock waits           MySQL: chênh lệch Innodb_row_lock_waits / Innodb_row_lock_time
                         PostgreSQL: lấy mẫu pg_stat_activity (wait_event_type = 'Lock')
"""
import argparse
import csv
import json
import math
import multiprocessing as mp
import os
import random
import statistics
import sys
import threading
import time
from array import array
from datetime import datetime

CONFIGS = {
    "pg-si": dict(engine="pg", label="PostgreSQL REPEATABLE READ (SI)",
                  iso="REPEATABLE READ", mode="explicit"),
    "pg-ssi": dict(engine="pg", label="PostgreSQL SERIALIZABLE (SSI)",
                   iso="SERIALIZABLE", mode="explicit"),
    "my-ser-ac0": dict(engine="my", label="MySQL/InnoDB SERIALIZABLE, autocommit=0",
                       iso="SERIALIZABLE", mode="ac0"),
    "my-ser-ac1": dict(engine="my", label="MySQL/InnoDB SERIALIZABLE, autocommit=1",
                       iso="SERIALIZABLE", mode="ac1"),
}
# Số round trip client <-> server cho mỗi lần thử (ghi vào kết quả để diễn giải mốc 1 worker).
ROUND_TRIPS = {"explicit": 3, "ac0": 2, "ac1": 1}

SQL_Q = "SELECT k FROM sibench ORDER BY v, k LIMIT 1"
SQL_U = "UPDATE sibench SET v = v + 1 WHERE k = %s"


# ---------------------------------------------------------------------------
# Kết nối
# ---------------------------------------------------------------------------
def connect(engine, db):
    if engine == "pg":
        import psycopg
        return psycopg.connect(db["pg_dsn"], autocommit=True)
    import pymysql
    return pymysql.connect(host=db["my_host"], port=db["my_port"], user=db["my_user"],
                           password=db["my_password"], database=db["my_db"], autocommit=True)


def setup_session(conn, cfg, db):
    if cfg["engine"] != "my":
        return
    with conn.cursor() as cur:
        cur.execute(f"SET SESSION TRANSACTION ISOLATION LEVEL {cfg['iso']}")
        cur.execute("SET autocommit = %d" % (1 if cfg["mode"] == "ac1" else 0))
        cur.execute("SET SESSION innodb_lock_wait_timeout = %d" % db["lock_wait_timeout"])


def classify(exc):
    """Trả về tên nguyên nhân nếu lỗi là loại nên retry, ngược lại None.
    Kiểm tra mã lỗi MySQL TRƯỚC: PyMySQL 2.x gán sqlstate='40001' cho cả lỗi 1213."""
    code = exc.args[0] if getattr(exc, "args", None) and isinstance(exc.args[0], int) else None
    if code == 1213:
        return "my_1213_deadlock"
    if code == 1205:
        return "my_1205_lock_wait_timeout"
    sqlstate = getattr(exc, "sqlstate", None)
    if sqlstate == "40001":
        msg = str(exc)
        if "concurrent update" in msg:
            return "pg_40001_concurrent_update"      # ww-conflict (first-updater-wins), cả SI lẫn SSI
        if "read/write dependencies" in msg:
            return "pg_40001_rw_dependencies"        # SSI phát hiện dangerous structure
        return "pg_40001_other"
    if sqlstate == "40P01":
        return "pg_40P01_deadlock"
    return None


# ---------------------------------------------------------------------------
# Worker (process riêng, một kết nối riêng)
# ---------------------------------------------------------------------------
def worker_main(wid, cfg, db, n_rows, read_ratio, max_retries, seed,
                barrier_ready, barrier_go, times, out_q):
    conn = connect(cfg["engine"], db)
    setup_session(conn, cfg, db)
    cur = conn.cursor()
    rnd = random.Random(seed * 100_003 + wid)
    engine, mode, iso = cfg["engine"], cfg["mode"], cfg["iso"]
    begin_sql = f"BEGIN ISOLATION LEVEL {iso}"

    def attempt(typ, key):
        if mode == "explicit":
            cur.execute(begin_sql)
        if typ == "Q":
            cur.execute(SQL_Q)
            cur.fetchall()
        else:
            cur.execute(SQL_U, (key,))
        if mode == "explicit":
            cur.execute("COMMIT")
        elif mode == "ac0":
            conn.commit()

    def rollback():
        try:
            if engine == "pg":
                cur.execute("ROLLBACK")
            else:
                conn.rollback()
        except Exception:  # noqa: BLE001
            pass

    lat = {"Q": array("d"), "U": array("d")}
    retries = {"Q": {}, "U": {}}          # nguyên nhân -> số lần thử bị hủy
    retried_req = {"Q": 0, "U": 0}        # request phải retry >= 1 lần (và commit được)
    failed_req = {"Q": 0, "U": 0}         # request bỏ cuộc (hết lượt retry / lỗi khác)
    other_errors = {}

    barrier_ready.wait()
    barrier_go.wait()
    t_start, t_end = times[0], times[1]

    while True:
        t0 = time.monotonic()
        if t0 >= t_end:
            break
        typ = "Q" if rnd.random() < read_ratio else "U"
        key = rnd.randrange(n_rows)
        causes = []
        ok = False
        for _ in range(max_retries + 1):
            try:
                attempt(typ, key)
                ok = True
                break
            except Exception as e:  # noqa: BLE001
                cause = classify(e)
                rollback()
                if cause is None:
                    name = f"{type(e).__name__}: {str(e).strip().splitlines()[0][:80]}"
                    other_errors[name] = other_errors.get(name, 0) + 1
                    break
                causes.append(cause)
                if time.monotonic() >= t_end:
                    break
        t1 = time.monotonic()
        if t0 >= t_start and t1 <= t_end:
            for c in causes:
                retries[typ][c] = retries[typ].get(c, 0) + 1
            if ok:
                lat[typ].append((t1 - t0) * 1000.0)
                if causes:
                    retried_req[typ] += 1
            else:
                failed_req[typ] += 1

    try:
        conn.close()
    except Exception:  # noqa: BLE001
        pass
    out_q.put(dict(wid=wid, lat={k: v.tobytes() for k, v in lat.items()}, retries=retries,
                   retried_req=retried_req, failed_req=failed_req, other_errors=other_errors))


# ---------------------------------------------------------------------------
# Chuẩn bị dữ liệu, kiểm tra kế hoạch thực thi, đo chờ khóa
# ---------------------------------------------------------------------------
def fs_type(path):
    """Loại filesystem chứa `path`, đọc từ /proc/mounts (không cần quyền đọc thư mục)."""
    try:
        path = os.path.realpath(path)
        best, best_fs = "", None
        with open("/proc/mounts") as f:
            for line in f:
                parts = line.split()
                mnt, fs = parts[1].replace("\\040", " "), parts[2]
                if (path == mnt or path.startswith(mnt.rstrip("/") + "/")) and len(mnt) >= len(best):
                    best, best_fs = mnt, fs
        return best_fs
    except OSError:
        return None


def server_storage(cfg, cur):
    """Thư mục dữ liệu, loại filesystem và các thiết lập ảnh hưởng tới chi phí commit."""
    if cfg["engine"] == "pg":
        cur.execute("SELECT name, setting FROM pg_settings WHERE name IN "
                    "('data_directory', 'synchronous_commit', 'fsync', 'shared_buffers', "
                    "'wal_sync_method', 'max_connections')")
        s = dict(cur.fetchall())
        data_dir = s.pop("data_directory")
    else:
        cur.execute("SELECT @@datadir, @@innodb_flush_log_at_trx_commit, "
                    "@@innodb_buffer_pool_size, @@sync_binlog, @@log_bin")
        data_dir, flush, bp, sync_binlog, log_bin = cur.fetchone()
        s = dict(innodb_flush_log_at_trx_commit=flush, innodb_buffer_pool_size=bp,
                 sync_binlog=sync_binlog, log_bin=log_bin)
    return dict(data_directory=data_dir, fs_type=fs_type(data_dir), settings=s)


def load_table(cfg, db, n_rows):
    conn = connect(cfg["engine"], db)
    cur = conn.cursor()
    storage = server_storage(cfg, cur)
    if db["storage"] == "tmpfs" and storage["fs_type"] != "tmpfs":
        raise RuntimeError(f"--storage tmpfs nhưng data directory {storage['data_directory']} "
                           f"nằm trên '{storage['fs_type']}'. Chạy ./tmpfs_db.sh start trước.")
    cur.execute("DROP TABLE IF EXISTS sibench")
    if cfg["engine"] == "pg":
        cur.execute("CREATE TABLE sibench (k INT PRIMARY KEY, v INT NOT NULL)")
        cur.execute("INSERT INTO sibench SELECT g, 0 FROM generate_series(0, %s) g", (n_rows - 1,))
        cur.execute("VACUUM ANALYZE sibench")
        cur.execute("EXPLAIN " + SQL_Q)
        plan = "\n".join(r[0] for r in cur.fetchall())
        full_scan = "Seq Scan on sibench" in plan
        cur.execute("SHOW server_version")
        version = "PostgreSQL " + cur.fetchone()[0]
    else:
        cur.execute("CREATE TABLE sibench (k INT PRIMARY KEY, v INT NOT NULL) ENGINE=InnoDB")
        rows = [(i, 0) for i in range(n_rows)]
        for i in range(0, n_rows, 5000):
            cur.executemany("INSERT INTO sibench VALUES (%s, %s)", rows[i:i + 5000])
        cur.execute("ANALYZE TABLE sibench")
        cur.fetchall()
        cur.execute("EXPLAIN FORMAT=TRADITIONAL " + SQL_Q)
        cols = [d[0] for d in cur.description]
        row = dict(zip(cols, cur.fetchone()))
        plan = json.dumps(row, default=str)
        full_scan = str(row.get("type")).upper() in ("ALL", "INDEX")
        cur.execute("SELECT VERSION()")
        version = "MySQL " + cur.fetchone()[0]
    cur.close()
    conn.close()
    return dict(plan=plan, full_scan=full_scan, version=version, storage=storage)


class PgLockSampler(threading.Thread):
    """Lấy mẫu pg_stat_activity: mỗi lần một backend chuyển sang wait_event_type='Lock'
    được đếm là một lượt chờ; thời gian chờ ~ số mẫu * chu kỳ. Lượt chờ ngắn hơn chu kỳ
    lấy mẫu có thể bị bỏ sót."""

    def __init__(self, db, interval_s, t_start, t_end):
        super().__init__(daemon=True)
        self.db, self.interval, self.t_start, self.t_end = db, interval_s, t_start, t_end
        self.waits = 0
        self.samples_waiting = 0
        self.polls = 0

    def run(self):
        conn = connect("pg", self.db)
        cur = conn.cursor()
        waiting_prev = set()
        while time.monotonic() < self.t_start:
            time.sleep(0.005)
        while time.monotonic() < self.t_end:
            cur.execute("SELECT pid FROM pg_stat_activity WHERE datname = current_database() "
                        "AND backend_type = 'client backend' AND wait_event_type = 'Lock'")
            waiting = {r[0] for r in cur.fetchall()}
            self.waits += len(waiting - waiting_prev)
            self.samples_waiting += len(waiting)
            self.polls += 1
            waiting_prev = waiting
            time.sleep(self.interval)
        conn.close()

    def result(self):
        return dict(source="pg_stat_activity sampling",
                    sample_interval_ms=self.interval * 1000, polls=self.polls,
                    count=self.waits, time_ms=round(self.samples_waiting * self.interval * 1000, 1))


def mysql_lock_counters(db):
    conn = connect("my", db)
    cur = conn.cursor()
    cur.execute("SHOW GLOBAL STATUS WHERE Variable_name IN "
                "('Innodb_row_lock_waits', 'Innodb_row_lock_time')")
    vals = {k: int(v) for k, v in cur.fetchall()}
    conn.close()
    return vals


# ---------------------------------------------------------------------------
# Một lượt chạy
# ---------------------------------------------------------------------------
def pct(sorted_vals, p):
    if not sorted_vals:
        return None
    idx = max(0, math.ceil(p / 100 * len(sorted_vals)) - 1)
    return round(sorted_vals[idx], 3)


def lat_stats(vals):
    s = sorted(vals)
    return dict(n=len(s), mean=round(statistics.fmean(s), 3) if s else None,
                p50=pct(s, 50), p95=pct(s, 95), p99=pct(s, 99),
                max=round(s[-1], 3) if s else None)


def run_one(name, n_rows, workers, rep, args, db):
    cfg = CONFIGS[name]
    info = load_table(cfg, db, n_rows)
    if not info["full_scan"]:
        print(f"    ! CẢNH BÁO: Q không quét toàn bảng. Plan: {info['plan']}")

    ctx = mp.get_context("spawn")
    barrier_ready = ctx.Barrier(workers + 1)
    barrier_go = ctx.Barrier(workers + 1)
    times = ctx.Array("d", 2)
    out_q = ctx.Queue()
    procs = [ctx.Process(target=worker_main,
                         args=(w, cfg, db, n_rows, args.read_ratio, args.max_retries,
                               args.seed + rep, barrier_ready, barrier_go, times, out_q))
             for w in range(workers)]
    for p in procs:
        p.start()
    barrier_ready.wait(timeout=60)            # mọi worker đã kết nối xong
    now = time.monotonic()
    t_start = now + args.warmup
    t_end = t_start + args.duration
    times[0], times[1] = t_start, t_end
    barrier_go.wait(timeout=60)

    sampler = None
    if cfg["engine"] == "pg":
        sampler = PgLockSampler(db, args.pg_sample_ms / 1000, t_start, t_end)
        sampler.start()
    else:
        time.sleep(max(0.0, t_start - time.monotonic()))
        before = mysql_lock_counters(db)
        time.sleep(max(0.0, t_end - time.monotonic()))
        after = mysql_lock_counters(db)

    results = [out_q.get(timeout=args.duration + args.warmup + args.lock_wait_timeout + 120)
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

    lat = {"Q": array("d"), "U": array("d")}
    retries = {"Q": {}, "U": {}}
    retried = {"Q": 0, "U": 0}
    failed = {"Q": 0, "U": 0}
    other = {}
    for r in results:
        for t in ("Q", "U"):
            a = array("d")
            a.frombytes(r["lat"][t])
            lat[t].extend(a)
            for c, n in r["retries"][t].items():
                retries[t][c] = retries[t].get(c, 0) + n
            retried[t] += r["retried_req"][t]
            failed[t] += r["failed_req"][t]
        for e, n in r["other_errors"].items():
            other[e] = other.get(e, 0) + n

    committed = len(lat["Q"]) + len(lat["U"])
    retry_total = {}
    for t in ("Q", "U"):
        for c, n in retries[t].items():
            retry_total[c] = retry_total.get(c, 0) + n
    return dict(
        config=name, label=cfg["label"], engine=cfg["engine"], db_version=info["version"],
        rows=n_rows, workers=workers, rep=rep, warmup_s=args.warmup, duration_s=args.duration,
        read_ratio=args.read_ratio, round_trips_per_attempt=ROUND_TRIPS[cfg["mode"]],
        committed=committed, committed_tps=round(committed / args.duration, 2),
        committed_by_type={t: len(lat[t]) for t in ("Q", "U")},
        latency_ms={"Q": lat_stats(lat["Q"]), "U": lat_stats(lat["U"]),
                    "all": lat_stats(list(lat["Q"]) + list(lat["U"]))},
        aborted_attempts=sum(retry_total.values()), aborted_by_cause=retry_total,
        aborted_by_type=retries, requests_retried=retried, requests_failed=failed,
        other_errors=other, lock_waits=lock, plan_full_scan=info["full_scan"],
        storage=dict(mode=db["storage"], **info["storage"]),
    )


# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("configs", nargs="*", default=list(CONFIGS),
                   help=f"cấu hình (mặc định: tất cả): {', '.join(CONFIGS)}")
    p.add_argument("--rows", default="10,100,1000,10000", help="kích thước bảng N, phân cách bởi dấu phẩy")
    p.add_argument("--workers", default="1,4,16", help="số worker đồng thời")
    p.add_argument("--warmup", type=float, default=30, help="giây làm nóng (không tính)")
    p.add_argument("--duration", type=float, default=120, help="giây đo")
    p.add_argument("--reps", type=int, default=5, help="số lần lặp mỗi điểm")
    p.add_argument("--read-ratio", type=float, default=0.5, help="xác suất chọn Q")
    p.add_argument("--max-retries", type=int, default=10, help="số lần retry tối đa mỗi request")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--pg-sample-ms", type=float, default=10, help="chu kỳ lấy mẫu pg_stat_activity")
    p.add_argument("--quick", action="store_true",
                   help="chạy thử nhanh: warmup 2s, đo 5s, 1 lần lặp")
    p.add_argument("--out", default="results", help="thư mục kết quả")
    p.add_argument("--storage", choices=["disk", "tmpfs"], default="disk",
                   help="disk: server chính của máy (mặc định). tmpfs: instance riêng do "
                        "./tmpfs_db.sh start dựng trên /dev/shm (PG 5433, MySQL 3307); "
                        "script từ chối chạy nếu data directory không nằm trên tmpfs")
    p.add_argument("--pg-dsn", default=os.environ.get("PG_DSN"))
    p.add_argument("--my-host", default=os.environ.get("MYSQL_HOST", "127.0.0.1"))
    p.add_argument("--my-port", type=int, default=os.environ.get("MYSQL_PORT"))
    p.add_argument("--my-user", default=os.environ.get("MYSQL_USER"))
    p.add_argument("--my-password", default=os.environ.get("MYSQL_PWD"))
    p.add_argument("--my-db", default=os.environ.get("MYSQL_DB", "ssi_demo"))
    p.add_argument("--lock-wait-timeout", type=int, default=50,
                   help="innodb_lock_wait_timeout (giây) cho các phiên MySQL")
    args = p.parse_args()
    if args.quick:
        args.warmup, args.duration, args.reps = 2, 5, 1
    bad = [c for c in args.configs if c not in CONFIGS]
    if bad:
        p.error(f"cấu hình không tồn tại: {bad}")
    rows = [int(x) for x in args.rows.split(",")]
    workers = [int(x) for x in args.workers.split(",")]
    # Giá trị mặc định theo --storage; tham số / biến môi trường truyền vào luôn được ưu tiên.
    if args.storage == "tmpfs":
        defaults = dict(pg_dsn="host=127.0.0.1 port=5433 user=postgres dbname=ssi_demo",
                        my_port=3307, my_user="ssi", my_password="")
    else:
        defaults = dict(pg_dsn="host=localhost port=5432 user=postgres dbname=ssi_demo",
                        my_port=3306, my_user="ssi", my_password="")
    for k, v in defaults.items():
        if getattr(args, k) is None:
            setattr(args, k, v)
    args.my_port = int(args.my_port)
    db = dict(pg_dsn=args.pg_dsn, my_host=args.my_host, my_port=args.my_port,
              my_user=args.my_user, my_password=args.my_password, my_db=args.my_db,
              lock_wait_timeout=args.lock_wait_timeout, storage=args.storage)

    out_dir = os.path.join(args.out, datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{args.storage}")
    os.makedirs(out_dir, exist_ok=True)
    n_runs = len(args.configs) * len(rows) * len(workers) * args.reps
    est_h = n_runs * (args.warmup + args.duration + 3) / 3600
    print(f"{n_runs} lượt chạy, ước tính ~{est_h:.1f} giờ. Kết quả: {out_dir}")
    meta = {k: v for k, v in vars(args).items() if k != "my_password"}
    with open(os.path.join(out_dir, "meta.json"), "w") as f:
        json.dump(dict(started=datetime.now().isoformat(), **meta), f, indent=2, ensure_ascii=False)

    runs = []
    runs_path = os.path.join(out_dir, "runs.jsonl")
    for name in args.configs:
        for n in rows:
            for w in workers:
                for rep in range(args.reps):
                    tag = f"{name} N={n} workers={w} rep={rep + 1}/{args.reps}"
                    print(f"  ▶ {tag}", flush=True)
                    try:
                        r = run_one(name, n, w, rep, args, db)
                    except Exception as e:  # noqa: BLE001
                        print(f"    ! lỗi: {type(e).__name__}: {e}")
                        continue
                    runs.append(r)
                    with open(runs_path, "a") as f:
                        f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    lq, lu = r["latency_ms"]["Q"], r["latency_ms"]["U"]
                    print(f"    TPS={r['committed_tps']:.1f}  p95 Q={lq['p95']} ms  "
                          f"p95 U={lu['p95']} ms  aborted={r['aborted_attempts']} "
                          f"{r['aborted_by_cause'] or ''}  lock_waits={r['lock_waits']['count']}"
                          f"  failed={sum(r['requests_failed'].values())}"
                          + (f"  other_errors={r['other_errors']}" if r["other_errors"] else ""),
                          flush=True)

    # Tóm tắt: trung vị qua các lần lặp
    groups = {}
    for r in runs:
        groups.setdefault((r["config"], r["rows"], r["workers"]), []).append(r)
    header = ["config", "rows", "workers", "reps", "committed_tps", "p95_Q_ms", "p95_U_ms",
              "p95_all_ms", "aborted_attempts", "requests_retried", "requests_failed",
              "lock_wait_count", "lock_wait_time_ms"]

    def med(vals):
        vals = [v for v in vals if v is not None]
        return round(statistics.median(vals), 3) if vals else None

    table = []
    for (c, n, w), rs in groups.items():
        table.append([c, n, w, len(rs),
                      med([r["committed_tps"] for r in rs]),
                      med([r["latency_ms"]["Q"]["p95"] for r in rs]),
                      med([r["latency_ms"]["U"]["p95"] for r in rs]),
                      med([r["latency_ms"]["all"]["p95"] for r in rs]),
                      med([r["aborted_attempts"] for r in rs]),
                      med([sum(r["requests_retried"].values()) for r in rs]),
                      med([sum(r["requests_failed"].values()) for r in rs]),
                      med([r["lock_waits"]["count"] for r in rs]),
                      med([r["lock_waits"]["time_ms"] for r in rs])])
    with open(os.path.join(out_dir, "summary.csv"), "w", newline="") as f:
        csv.writer(f).writerows([header] + table)
    print("\n=== Tóm tắt (trung vị qua các lần lặp) ===")
    print(" | ".join(header))
    for row in table:
        print(" | ".join(str(x) for x in row))
    print(f"\nChi tiết từng lượt: {runs_path}")


if __name__ == "__main__":
    sys.exit(main())
