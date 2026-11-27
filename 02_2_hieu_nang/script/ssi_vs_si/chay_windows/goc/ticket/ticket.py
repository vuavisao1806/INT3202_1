#!/usr/bin/env python3
"""
Benchmark bán vé: PostgreSQL SI, PostgreSQL SSI và MySQL/InnoDB SERIALIZABLE.

Kịch bản: mở bán 4 hạng vé (Kim cương 1.000, Vàng 5.000, Bạc 10.000, Đồng 20.000).
Có U người (tổng số yêu cầu mua, ví dụ 100k hoặc 1M) xếp hàng; W worker lấy lần lượt
từng yêu cầu và chạy giao dịch mua một vé. Mỗi yêu cầu chọn đều một hạng (25 %).
Một yêu cầu kết thúc bằng: mua được / hết vé / thất bại (bị hủy quá --max-retries lần).
Mỗi lần retry dùng lại đúng tham số của lần thử đầu.

Hai cách viết giao dịch mua vé (--mode):
  count-insert : SELECT COUNT(*) vé đã bán của hạng X; nếu < quota thì INSERT một vé.
                 Dưới SI hai người cùng đếm rồi cùng chèn -> BÁN VƯỢT (phantom).
  counter      : UPDATE inventory SET remaining = remaining - 1 WHERE remaining > 0;
                 đổi được 1 hàng thì INSERT một vé. Đúng ở cả ba cấu hình; xung đột là
                 ghi-ghi trên hàng tồn kho: InnoDB chờ rồi đọc giá trị mới, PostgreSQL
                 chờ rồi báo 40001 "concurrent update" và phải làm lại cả giao dịch.

Chi phí retry (--cost); phần chuẩn bị đặt TRƯỚC lúc lấy khóa:
  cheap      : không có phần chuẩn bị.
  expensive  : --prep-queries câu SELECT tra cứu price_rule để tính giá (mỗi lần retry
               phải làm lại; thời gian giữ khóa không đổi).
  pay-inside : như cheap, nhưng ngủ --pay-ms SAU khi ghi, trước COMMIT (giả lập gọi cổng
               thanh toán trong lúc giữ khóa).

Ba lệnh:
    ticket.py load --engine pg|my
    ticket.py run CONFIG... [--mode ...] [--cost ...] [--users ...] [--workers ...]
    ticket.py drop --engine pg|my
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

CONFIGS = {
    "pg-si": dict(engine="pg", label="PostgreSQL REPEATABLE READ (SI)", iso="REPEATABLE READ"),
    "pg-ssi": dict(engine="pg", label="PostgreSQL SERIALIZABLE (SSI)", iso="SERIALIZABLE"),
    "my-ser": dict(engine="my", label="MySQL/InnoDB SERIALIZABLE (START TRANSACTION, SELECT thành FOR SHARE)",
                   iso="SERIALIZABLE"),
}
TYPES = {1: ("diamond", 1000), 2: ("gold", 5000), 3: ("silver", 10000), 4: ("bronze", 20000)}
# [Windows] máy chạy trên đĩa chậm hơn tmpfs nhiều lần: TICKET_QUOTA_SCALE thu nhỏ số vé mỗi hạng
# (đặt cùng --users thu nhỏ theo cùng tỉ lệ để giữ tỉ lệ cầu/cung). Worker spawn đọc lại cùng biến.
_SCALE = float(os.environ.get("TICKET_QUOTA_SCALE", "1"))
TYPES = {t: (n, max(1, round(q * _SCALE))) for t, (n, q) in TYPES.items()}
N_PRICE_RULES = 50_000
TABLES = ["ticket_type", "inventory", "ticket_sale", "price_rule"]
OUTCOMES = ["bought", "soldout", "failed"]


def ddl(engine):
    e = " ENGINE=InnoDB" if engine == "my" else ""
    num = "DECIMAL" if engine == "my" else "NUMERIC"
    out = [
        f"CREATE TABLE ticket_type (type INT PRIMARY KEY, name VARCHAR(20), quota INT NOT NULL, "
        f"base_price {num}(10,2) NOT NULL){e}",
        f"CREATE TABLE inventory (type INT PRIMARY KEY, remaining INT NOT NULL){e}",
        f"CREATE TABLE ticket_sale (request_id INT PRIMARY KEY, type INT NOT NULL, "
        f"price {num}(10,2) NOT NULL, worker INT NOT NULL){e}",
        f"CREATE TABLE price_rule (id INT PRIMARY KEY, type INT NOT NULL, value INT NOT NULL){e}",
        "CREATE INDEX ix_sale_type ON ticket_sale (type)",
    ]
    return out


def connect(engine, db, dbname, autocommit=True):
    if engine == "pg":
        import psycopg
        return psycopg.connect(f"{db['pg_dsn']} dbname={dbname or 'postgres'}", autocommit=autocommit)
    import pymysql
    return pymysql.connect(host=db["my_host"], port=db["my_port"], user=db["my_user"],
                           password=db["my_password"], database=dbname, autocommit=autocommit)


def sibench_db(db, dbname):
    return dict(db, pg_dsn=f"{db['pg_dsn']} dbname={dbname}", my_db=dbname)


def drop_dbs(engine, admin_cur, names):
    for n in names:
        admin_cur.execute(f"DROP DATABASE IF EXISTS {n}" + (" WITH (FORCE)" if engine == "pg" else ""))


def cmd_load(args, db):
    eng = args.engine
    admin = connect(eng, db, None)
    with admin.cursor() as cur:
        drop_dbs(eng, cur, ("ticket_run", "ticket_base"))
        cur.execute("CREATE DATABASE ticket_base")
    admin.close()
    rnd = random.Random(args.seed)
    conn = connect(eng, db, "ticket_base")
    with conn.cursor() as cur:
        for s in ddl(eng):
            cur.execute(s)
        cur.executemany("INSERT INTO ticket_type VALUES (%s, %s, %s, %s)",
                        [(t, n, q, 100.0 * (5 - t)) for t, (n, q) in TYPES.items()])
        cur.executemany("INSERT INTO inventory VALUES (%s, %s)", [(t, q) for t, (n, q) in TYPES.items()])
        rows = [(i, i % 4 + 1, rnd.randint(1, 100)) for i in range(1, N_PRICE_RULES + 1)]
        for i in range(0, len(rows), 5000):
            cur.executemany("INSERT INTO price_rule VALUES (%s, %s, %s)", rows[i:i + 5000])
        if eng == "pg":
            cur.execute("VACUUM ANALYZE")
            cur.execute("CHECKPOINT")
        else:
            for t in TABLES:
                cur.execute(f"ANALYZE TABLE {t}")
                cur.fetchall()
    conn.close()
    print(f"[{eng}] ticket_base: {TYPES}, price_rule {N_PRICE_RULES} hàng", flush=True)


def cmd_drop(args, db):
    admin = connect(args.engine, db, None)
    with admin.cursor() as cur:
        drop_dbs(args.engine, cur, ("ticket_run", "ticket_base"))
    admin.close()
    print(f"[{args.engine}] đã xóa ticket_run, ticket_base")


def reset_run_db(engine, db):
    t0 = time.monotonic()
    admin = connect(engine, db, None)
    with admin.cursor() as cur:
        drop_dbs(engine, cur, ("ticket_run",))
        if engine == "pg":
            cur.execute("CREATE DATABASE ticket_run TEMPLATE ticket_base STRATEGY FILE_COPY")
        else:
            cur.execute("CREATE DATABASE ticket_run")
            for t in TABLES:
                cur.execute(f"CREATE TABLE ticket_run.{t} LIKE ticket_base.{t}")
                cur.execute(f"INSERT INTO ticket_run.{t} SELECT * FROM ticket_base.{t}")
            for t in TABLES:
                cur.execute(f"ANALYZE TABLE ticket_run.{t}")
                cur.fetchall()
    admin.close()
    return round(time.monotonic() - t0, 1)


# ---------------------------------------------------------------------------
class Purchase:
    """Một lần thử mua vé. Trả về 'bought' hoặc 'soldout'; ném exception nếu bị hủy."""

    def __init__(self, cur, mode, cost, prep_queries, pay_ms, wid):
        self.cur, self.mode, self.cost = cur, mode, cost
        self.prep_queries, self.pay_s, self.wid = prep_queries, pay_ms / 1000, wid
        self.quota = {t: q for t, (n, q) in TYPES.items()}

    def run(self, req, typ, rnd):
        cur = self.cur
        price = 100.0 * (5 - typ)
        if self.cost == "expensive":
            # Tính giá: tra cứu các quy tắc giá / phí / ưu đãi (bảng tĩnh, không ai ghi).
            acc = 0
            for _ in range(self.prep_queries):
                cur.execute("SELECT value FROM price_rule WHERE id = %s",
                            (rnd.randint(1, N_PRICE_RULES),))
                acc += cur.fetchone()[0]
            price += acc % 50
        if self.mode == "count-insert":
            cur.execute("SELECT COUNT(*) FROM ticket_sale WHERE type = %s", (typ,))
            if cur.fetchone()[0] >= self.quota[typ]:
                return "soldout"
        else:
            cur.execute("UPDATE inventory SET remaining = remaining - 1 "
                        "WHERE type = %s AND remaining > 0", (typ,))
            if cur.rowcount == 0:
                return "soldout"
        cur.execute("INSERT INTO ticket_sale VALUES (%s, %s, %s, %s)", (req, typ, price, self.wid))
        if self.cost == "pay-inside":
            time.sleep(self.pay_s)
        return "bought"


def worker_main(wid, cfg, db, opts, seed, n_users, next_req, barrier_ready, barrier, times, out_q):
    engine = cfg["engine"]
    conn = connect(engine, db, "ticket_run")
    cur = conn.cursor()
    if engine == "my":
        cur.execute(f"SET SESSION TRANSACTION ISOLATION LEVEL {cfg['iso']}")
        cur.execute("SET SESSION innodb_lock_wait_timeout = %d" % opts["lock_wait_timeout"])
    else:
        if opts["pg_deadlock_timeout"]:
            cur.execute(f"SET deadlock_timeout = '{opts['pg_deadlock_timeout']}'")
        if not opts["pg_allow_seqscan"]:
            # inventory chỉ có 4 hàng nên planner chọn Seq Scan cho UPDATE ... WHERE type = X
            # -> SIReadLock cấp relation -> mua hạng này "xung đột" với mua hạng khác dưới SSI
            # (chạy thử: hàng chục nghìn abort rw_dependencies dù không ai đọc ticket_sale).
            # InnoDB luôn tra theo PRIMARY KEY; ép PG làm giống vậy (như ../dbt2pp).
            cur.execute("SET enable_seqscan = off")
    p = Purchase(cur, opts["mode"], opts["cost"], opts["prep_queries"], opts["pay_ms"], wid)
    begin_sql = (f"BEGIN ISOLATION LEVEL {cfg['iso']}" if engine == "pg" else "START TRANSACTION")

    lat = {o: array("d") for o in OUTCOMES}
    per_type = {t: dict(bought=0, soldout=0, failed=0, last_buy_s=None, first_soldout_s=None)
                for t in TYPES}
    aborts, other = {}, {}
    attempts = 0
    wasted_s = 0.0
    barrier_ready.wait()      # [Windows] báo đã kết nối xong
    barrier.wait()
    t0, deadline = times[0], times[1]
    # Barrier có thể mở trước t0 (tiến trình chính đặt t0 = now + 0.2 rồi mới wait):
    # chờ tới đúng t0 để mọi mốc thời gian (sellout, sale_phase, total) tính từ lúc bắt đầu thật.
    time.sleep(max(0.0, t0 - time.monotonic()))
    truncated = False

    while True:
        with next_req.get_lock():
            req = next_req.value
            next_req.value += 1
        if req >= n_users:
            break
        if time.monotonic() >= deadline:
            truncated = True
            break
        r_start = time.monotonic()
        outcome = None
        for _ in range(opts["max_retries"] + 1):
            rnd = random.Random(seed * 1_000_003 + req)     # cùng tham số ở mọi lần thử
            typ = rnd.randint(1, 4)
            attempts += 1
            a_start = time.monotonic()
            try:
                cur.execute(begin_sql)
                outcome = p.run(req, typ, rnd)
                cur.execute("COMMIT")
                break
            except Exception as e:  # noqa: BLE001
                cause = classify(e)
                try:
                    cur.execute("ROLLBACK")
                except Exception:  # noqa: BLE001
                    pass
                wasted_s += time.monotonic() - a_start
                outcome = None
                if cause is None:
                    k = f"{type(e).__name__}: {str(e).strip().splitlines()[0][:90]}"
                    other[k] = other.get(k, 0) + 1
                    break
                aborts[cause] = aborts.get(cause, 0) + 1
        now = time.monotonic()
        o = outcome or "failed"
        lat[o].append((now - r_start) * 1000.0)
        pt = per_type[typ]
        pt[o] += 1
        rel = now - t0
        if o == "bought":
            pt["last_buy_s"] = rel if pt["last_buy_s"] is None else max(pt["last_buy_s"], rel)
        elif o == "soldout" and pt["first_soldout_s"] is None:
            pt["first_soldout_s"] = rel
    conn.close()
    out_q.put(dict(wid=wid, lat={o: a.tobytes() for o, a in lat.items()}, per_type=per_type,
                   aborts=aborts, other=other, attempts=attempts, wasted_ms=wasted_s * 1000,
                   end_s=time.monotonic() - t0, truncated=truncated))


def cpu_times():
    # [Windows] không có /proc/stat: dùng psutil (tổng thời gian CPU, thời gian rảnh)
    import psutil
    t = psutil.cpu_times()
    return sum(t), t.idle


def run_one(name, mode, cost, n_users, workers, rep, args, db):
    cfg = CONFIGS[name]
    engine = cfg["engine"]
    reset_s = reset_run_db(engine, db)
    sdb = sibench_db(db, "ticket_run")
    opts = dict(mode=mode, cost=cost, prep_queries=args.prep_queries, pay_ms=args.pay_ms,
                max_retries=args.max_retries, lock_wait_timeout=args.lock_wait_timeout,
                pg_deadlock_timeout=args.pg_deadlock_timeout, pg_allow_seqscan=args.pg_allow_seqscan)
    ctx = mp.get_context("spawn")
    barrier_ready = ctx.Barrier(workers + 1)   # [Windows] đợi mọi worker kết nối xong
    barrier = ctx.Barrier(workers + 1)
    times = ctx.Array("d", 2)
    next_req = ctx.Value("q", 0)
    out_q = ctx.Queue()
    procs = [ctx.Process(target=worker_main,
                         args=(w, cfg, db, opts, args.seed + rep, n_users, next_req, barrier_ready, barrier, times, out_q))
             for w in range(workers)]
    for p in procs:
        p.start()
    barrier_ready.wait(timeout=180)   # [Windows] thay cho time.sleep(0.5)
    t0 = time.monotonic() + 0.2
    times[0], times[1] = t0, t0 + args.max_run_s
    sampler = None
    if engine == "pg":
        sampler = PgLockSampler(sdb, args.pg_sample_ms / 1000, t0, t0 + args.max_run_s + 60)
        sampler.start()
    before = mysql_lock_counters(sdb) if engine == "my" else None
    cpu0 = cpu_times()
    barrier.wait(timeout=120)
    results = [out_q.get(timeout=args.max_run_s + 300) for _ in procs]
    cpu1 = cpu_times()
    for p in procs:
        p.join()
    if sampler:
        sampler.t_end = time.monotonic()
        sampler.join()
        lock = sampler.result()
    else:
        after = mysql_lock_counters(sdb)
        lock = dict(source="SHOW GLOBAL STATUS (server-wide delta)",
                    count=after["Innodb_row_lock_waits"] - before["Innodb_row_lock_waits"],
                    time_ms=after["Innodb_row_lock_time"] - before["Innodb_row_lock_time"])

    conn = connect(engine, db, "ticket_run")
    with conn.cursor() as cur:
        cur.execute("SELECT type, COUNT(*) FROM ticket_sale GROUP BY type")
        sold_db = {int(t): int(n) for t, n in cur.fetchall()}
        cur.execute("SELECT type, remaining FROM inventory")
        remaining = {int(t): int(n) for t, n in cur.fetchall()}
    conn.close()

    lat = {o: array("d") for o in OUTCOMES}
    per_type = {t: dict(bought=0, soldout=0, failed=0, last_buy_s=None, first_soldout_s=None) for t in TYPES}
    aborts, other = {}, {}
    attempts, wasted_ms = 0, 0.0
    for r in results:
        for o in OUTCOMES:
            a = array("d")
            a.frombytes(r["lat"][o])
            lat[o].extend(a)
        for t, d in r["per_type"].items():
            t = int(t)
            for o in OUTCOMES:
                per_type[t][o] += d[o]
            for k, f in (("last_buy_s", max), ("first_soldout_s", min)):
                if d[k] is not None:
                    per_type[t][k] = d[k] if per_type[t][k] is None else f(per_type[t][k], d[k])
        for c, n in r["aborts"].items():
            aborts[c] = aborts.get(c, 0) + n
        for c, n in r["other"].items():
            other[c] = other.get(c, 0) + n
        attempts += r["attempts"]
        wasted_ms += r["wasted_ms"]
    total_s = max(r["end_s"] for r in results)
    done = sum(len(a) for a in lat.values())
    for t, (n, q) in TYPES.items():
        pt = per_type[t]
        pt.update(name=n, quota=q, sold_db=sold_db.get(t, 0), oversell=max(0, sold_db.get(t, 0) - q),
                  remaining=remaining.get(t))
    sale_end = max((pt["last_buy_s"] or 0) for pt in per_type.values())
    sold_total = sum(pt["sold_db"] for pt in per_type.values())
    n_aborts = sum(aborts.values())
    tot, idle = cpu1[0] - cpu0[0], cpu1[1] - cpu0[1]
    return dict(
        config=name, label=cfg["label"], engine=engine, mode=mode, cost=cost, users=n_users,
        workers=workers, rep=rep, reset_s=reset_s, truncated=any(r["truncated"] for r in results),
        pg_deadlock_timeout=args.pg_deadlock_timeout if engine == "pg" else None,
        pg_enable_seqscan=args.pg_allow_seqscan if engine == "pg" else None,
        prep_queries=args.prep_queries if cost == "expensive" else None,
        pay_ms=args.pay_ms if cost == "pay-inside" else None,
        total_s=round(total_s, 3), requests_done=done, req_per_s=round(done / total_s, 1) if total_s else None,
        sale_phase_s=round(sale_end, 3), sold_total=sold_total,
        tickets_per_s_sale=round(sold_total / sale_end, 1) if sale_end else None,
        oversell_total=sum(pt["oversell"] for pt in per_type.values()),
        outcomes={o: len(lat[o]) for o in OUTCOMES}, per_type=per_type,
        attempts=attempts, attempts_per_req=round(attempts / done, 4) if done else None,
        aborts_by_cause=aborts, abort_rate_pct=round(100 * n_aborts / attempts, 4) if attempts else None,
        wasted_ms=round(wasted_ms, 1), lock_waits=lock, other_errors=other,
        latency_ms={o: lat_stats(lat[o]) for o in OUTCOMES},
        cpu_busy_pct=round(100 * (tot - idle) / tot, 1) if tot else None,
    )


def cmd_run(args, db):
    bad = [c for c in args.configs if c not in CONFIGS]
    if bad:
        raise SystemExit(f"cấu hình không tồn tại: {bad}")
    modes = args.mode.split(",")
    costs = args.cost.split(",")
    users = [int(float(x)) for x in args.users.split(",")]
    workers = [int(x) for x in args.workers.split(",")]
    versions, storage = {}, {}
    for eng in sorted({CONFIGS[c]["engine"] for c in args.configs}):
        conn = connect(eng, db, "ticket_base")
        with conn.cursor() as cur:
            storage[eng] = server_storage(dict(engine=eng), cur)
            if not args.allow_disk and storage[eng]["fs_type"] != "tmpfs":
                raise SystemExit(f"{storage[eng]['data_directory']} không nằm trên tmpfs")
            cur.execute("SHOW server_version" if eng == "pg" else "SELECT VERSION()")
            versions[eng] = cur.fetchone()[0]
        conn.close()
    out_dir = os.path.join(args.out, datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    n_runs = len(args.configs) * len(modes) * len(costs) * len(users) * len(workers) * args.reps
    print(f"{n_runs} lượt chạy. Kết quả: {out_dir}", flush=True)
    meta = {k: v for k, v in vars(args).items() if k not in ("my_password", "func")}
    with open(os.path.join(out_dir, "meta.json"), "w") as f:
        json.dump(dict(started=datetime.now().isoformat(), versions=versions, storage=storage,
                       types=TYPES, **meta), f, indent=2, ensure_ascii=False, default=str)
    runs, path = [], os.path.join(out_dir, "runs.jsonl")
    for mode in modes:
        for cost in costs:
            for u in users:
                for w in workers:
                    for name in args.configs:
                        for rep in range(args.reps):
                            print(f"  ▶ {name} mode={mode} cost={cost} users={u} workers={w} "
                                  f"rep={rep + 1}/{args.reps}", flush=True)
                            try:
                                r = run_one(name, mode, cost, u, w, rep, args, db)
                            except Exception as e:  # noqa: BLE001
                                print(f"    ! lỗi: {type(e).__name__}: {e}", flush=True)
                                continue
                            runs.append(r)
                            with open(path, "a") as f:
                                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                            so = {TYPES[t][0]: r["per_type"][t]["last_buy_s"] for t in TYPES}
                            print(f"    total={r['total_s']}s req/s={r['req_per_s']} sale={r['sale_phase_s']}s "
                                  f"tickets/s={r['tickets_per_s_sale']} OVERSELL={r['oversell_total']} "
                                  f"{r['outcomes']} abort={r['abort_rate_pct']}% {r['aborts_by_cause'] or ''} "
                                  f"wasted={r['wasted_ms']:.0f}ms lock_wait={r['lock_waits']['time_ms']}ms "
                                  f"p95_buy={r['latency_ms']['bought']['p95']} cpu={r['cpu_busy_pct']}% "
                                  f"sellout={so}" + (" TRUNCATED" if r["truncated"] else "")
                                  + (f" other={r['other_errors']}" if r["other_errors"] else ""), flush=True)
    write_summary(runs, out_dir)


def write_summary(runs, out_dir):
    def med(vals):
        vals = [v for v in vals if v is not None]
        return round(statistics.median(vals), 3) if vals else None

    groups = {}
    for r in runs:
        groups.setdefault((r["config"], r["mode"], r["cost"], r["users"], r["workers"]), []).append(r)
    header = (["config", "mode", "cost", "users", "workers", "reps", "total_s", "req_per_s",
               "sale_phase_s", "tickets_per_s_sale"]
              + [f"sellout_{TYPES[t][0]}_s" for t in TYPES]
              + ["oversell_total"] + [f"oversell_{TYPES[t][0]}" for t in TYPES]
              + ["bought", "soldout", "failed", "attempts_per_req", "abort_rate_pct", "abort_causes",
                 "wasted_ms", "lock_wait_count", "lock_wait_ms", "p50_buy_ms", "p95_buy_ms", "p99_buy_ms",
                 "p95_soldout_ms", "cpu_busy_pct", "truncated"])
    table = []
    for k, rs in groups.items():
        causes = {}
        for r in rs:
            for c, n in r["aborts_by_cause"].items():
                causes[c] = causes.get(c, 0) + n
        table.append(list(k) + [len(rs), med([r["total_s"] for r in rs]), med([r["req_per_s"] for r in rs]),
                                med([r["sale_phase_s"] for r in rs]), med([r["tickets_per_s_sale"] for r in rs])]
                     + [med([r["per_type"][t]["last_buy_s"] for r in rs]) for t in TYPES]
                     + [med([r["oversell_total"] for r in rs])]
                     + [med([r["per_type"][t]["oversell"] for r in rs]) for t in TYPES]
                     + [med([r["outcomes"][o] for r in rs]) for o in OUTCOMES]
                     + [med([r["attempts_per_req"] for r in rs]), med([r["abort_rate_pct"] for r in rs]),
                        ";".join(f"{c}={n}" for c, n in sorted(causes.items())),
                        med([r["wasted_ms"] for r in rs]), med([r["lock_waits"]["count"] for r in rs]),
                        med([r["lock_waits"]["time_ms"] for r in rs]),
                        med([r["latency_ms"]["bought"]["p50"] for r in rs]),
                        med([r["latency_ms"]["bought"]["p95"] for r in rs]),
                        med([r["latency_ms"]["bought"]["p99"] for r in rs]),
                        med([r["latency_ms"]["soldout"]["p95"] for r in rs]),
                        med([r["cpu_busy_pct"] for r in rs]), any(r["truncated"] for r in rs)])
    with open(os.path.join(out_dir, "summary.csv"), "w", newline="") as f:
        csv.writer(f).writerows([header] + table)
    print("\n=== Tóm tắt (trung vị qua các lần lặp) ===")
    print(" | ".join(header))
    for row in table:
        print(" | ".join(str(x) for x in row))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pg-dsn", default=os.environ.get("PG_DSN", "host=127.0.0.1 port=5433 user=postgres"))
    p.add_argument("--my-host", default="127.0.0.1")
    p.add_argument("--my-port", type=int, default=3307)
    p.add_argument("--my-user", default="ssi")
    p.add_argument("--my-password", default=os.environ.get("MYSQL_PWD", ""))
    p.add_argument("--allow-disk", action="store_true")
    p.add_argument("--seed", type=int, default=42)
    sub = p.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("load")
    pl.add_argument("--engine", choices=["pg", "my"], required=True)
    pl.set_defaults(func=cmd_load)
    pd = sub.add_parser("drop")
    pd.add_argument("--engine", choices=["pg", "my"], required=True)
    pd.set_defaults(func=cmd_drop)
    pr = sub.add_parser("run")
    pr.add_argument("configs", nargs="+", help=f"một hoặc nhiều: {', '.join(CONFIGS)}")
    pr.add_argument("--mode", default="counter", help="count-insert, counter (danh sách)")
    pr.add_argument("--cost", default="cheap", help="cheap, expensive, pay-inside (danh sách)")
    pr.add_argument("--users", default="100000", help="tổng số yêu cầu mua (danh sách)")
    pr.add_argument("--workers", default="1,4,16,32,64")
    pr.add_argument("--reps", type=int, default=3)
    pr.add_argument("--prep-queries", type=int, default=20, help="số câu tra cứu ở cost=expensive")
    pr.add_argument("--pay-ms", type=float, default=10, help="thời gian ngủ ở cost=pay-inside")
    pr.add_argument("--max-retries", type=int, default=10)
    pr.add_argument("--max-run-s", type=float, default=1800, help="dừng nhận yêu cầu mới sau ngần này giây")
    pr.add_argument("--lock-wait-timeout", type=int, default=50)
    pr.add_argument("--pg-deadlock-timeout", default="20ms")
    pr.add_argument("--pg-sample-ms", type=float, default=10)
    pr.add_argument("--pg-allow-seqscan", action="store_true",
                    help="KHÔNG đặt enable_seqscan=off cho phiên PG (tái hiện abort do SIReadLock cấp relation)")
    pr.add_argument("--out", default="results")
    pr.set_defaults(func=cmd_run)
    args = p.parse_args()
    db = dict(pg_dsn=args.pg_dsn, my_host=args.my_host, my_port=args.my_port,
              my_user=args.my_user, my_password=args.my_password)
    args.func(args, db)


if __name__ == "__main__":
    sys.exit(main())
