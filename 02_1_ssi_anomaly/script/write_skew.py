#!/usr/bin/env python3
"""
Demo write skew "hai bác sĩ trực" (Ports & Grittner 2012, §2.1.1, Hình 1).

Ràng buộc nghiệp vụ: luôn còn ít nhất 1 bác sĩ đang trực.
Mỗi giao dịch: đếm số bác sĩ đang trực; nếu >= 2 thì cho bác sĩ của mình nghỉ.

Lịch chạy cố định (cả hai cùng đọc xong trước khi bên nào ghi):
    T1: BEGIN            T1: đếm (thấy 2)
    T2: BEGIN            T2: đếm (thấy 2)
    T1: UPDATE Alice     T2: UPDATE Bob
    T1: COMMIT           T2: COMMIT
Giao dịch nào bị hủy (40001 / deadlock 1213 / lock wait timeout 1205) được chạy lại
toàn bộ sau khi lịch kết thúc (đúng như PostgreSQL §13.5 khuyến nghị).

Mỗi phiên chạy trên một thread và kết nối riêng. Nếu một câu lệnh chưa trả về sau
--block-threshold giây, nó được ghi là ĐANG CHỜ KHÓA và lịch chạy tiếp sang bước sau.
"""
import argparse
import os
import queue
import sys
import threading
import time

# ---------------------------------------------------------------------------
# Cấu hình thí nghiệm
# ---------------------------------------------------------------------------
CONFIGS = {
    "pg-rr": dict(
        engine="pg", label="PostgreSQL REPEATABLE READ (SI)",
        setup=[],
        begin=["BEGIN ISOLATION LEVEL REPEATABLE READ"],
        commit=["COMMIT"],
    ),
    "pg-ser": dict(
        engine="pg", label="PostgreSQL SERIALIZABLE (SSI)",
        setup=[],
        begin=["BEGIN ISOLATION LEVEL SERIALIZABLE"],
        commit=["COMMIT"],
    ),
    "my-rr": dict(
        engine="my", label="MySQL/InnoDB REPEATABLE READ, autocommit=0",
        setup=["SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ",
               "SET autocommit = 0"],
        begin=[],                      # giao dịch tự mở ở câu lệnh đầu tiên
        commit=["COMMIT"],
    ),
    "my-ser": dict(
        engine="my", label="MySQL/InnoDB SERIALIZABLE, autocommit=0",
        setup=["SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE",
               "SET autocommit = 0"],
        begin=[],
        commit=["COMMIT"],
    ),
    "my-ser-ac1": dict(
        engine="my", label="MySQL/InnoDB SERIALIZABLE, autocommit=1 (mỗi câu là 1 giao dịch)",
        setup=["SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE",
               "SET autocommit = 1"],
        begin=[],                      # không có ranh giới giao dịch bao quanh nghiệp vụ
        commit=[],
    ),
}

DOCTOR = {"T1": "Alice", "T2": "Bob"}

SQL_COUNT = "SELECT COUNT(*) FROM doctors WHERE on_call = TRUE"
SQL_OFF = "UPDATE doctors SET on_call = FALSE WHERE name = '{name}'"

SCHEDULE = [
    ("T1", "begin"), ("T1", "read"),
    ("T2", "begin"), ("T2", "read"),
    ("T1", "write"), ("T2", "write"),
    ("T1", "commit"), ("T2", "commit"),
]


# ---------------------------------------------------------------------------
# Kết nối
# ---------------------------------------------------------------------------
def make_factory(engine, args):
    if engine == "pg":
        import psycopg

        def connect():
            # autocommit=True ở driver: tự gửi BEGIN/COMMIT để kiểm soát chính xác ranh giới.
            return psycopg.connect(args.pg_dsn, autocommit=True)
        return connect

    import pymysql

    def connect():
        conn = pymysql.connect(host=args.my_host, port=args.my_port, user=args.my_user,
                               password=args.my_password, database=args.my_db,
                               autocommit=True)
        with conn.cursor() as cur:
            cur.execute(f"SET SESSION innodb_lock_wait_timeout = {args.lock_wait_timeout}")
        return conn
    return connect


def error_kind(exc):
    """Phân loại lỗi để biết có nên chạy lại giao dịch hay không.
    Kiểm tra mã lỗi MySQL TRƯỚC: PyMySQL 2.x gán sqlstate='40001' cho cả lỗi 1213."""
    code = exc.args[0] if getattr(exc, "args", None) and isinstance(exc.args[0], int) else None
    if code == 1213:
        return "deadlock(1213)"
    if code == 1205:
        return "lock_wait_timeout(1205)"
    sqlstate = getattr(exc, "sqlstate", None)
    if sqlstate == "40001":
        return "serialization_failure(40001)"
    if sqlstate == "40P01":
        return "deadlock(40P01)"
    return None


def short(exc):
    msg = str(exc).strip().splitlines()[0] if str(exc).strip() else repr(exc)
    return msg[:110]


# ---------------------------------------------------------------------------
# Phiên làm việc chạy trên thread riêng
# ---------------------------------------------------------------------------
class Session(threading.Thread):
    def __init__(self, name, factory):
        super().__init__(daemon=True)
        self.name_ = name
        self.factory = factory
        self.q_in = queue.Queue()
        self.q_out = queue.Queue()
        self.ready = threading.Event()
        self.conn = None
        self.connect_error = None

    def run(self):
        try:
            self.conn = self.factory()
        except Exception as e:  # noqa: BLE001
            self.connect_error = e
        self.ready.set()
        if self.connect_error:
            return
        while True:
            sql = self.q_in.get()
            if sql is None:
                break
            t0 = time.perf_counter()
            try:
                cur = self.conn.cursor()
                cur.execute(sql)
                rows = cur.fetchall() if cur.description else None
                cur.close()
                self.q_out.put(("ok", rows, time.perf_counter() - t0))
            except Exception as e:  # noqa: BLE001
                self.q_out.put(("err", e, time.perf_counter() - t0))
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass

    def stop(self):
        self.q_in.put(None)


class Runner:
    def __init__(self, cfg, args):
        self.cfg = cfg
        self.args = args
        self.t0 = time.perf_counter()
        self.factory = make_factory(cfg["engine"], args)
        self.sessions = {}
        self.pending = {}       # tên phiên -> (sql, thời điểm gửi, kind, callback)
        self.state = {}         # tên phiên -> dict(count=..., aborted=..., why=...)
        self.retries = {}

    # ---- log -------------------------------------------------------------
    def log(self, who, text):
        ms = (time.perf_counter() - self.t0) * 1000
        print(f"  {ms:8.0f} ms  {who:<3} {text}", flush=True)

    # ---- chuẩn bị dữ liệu ----------------------------------------------
    def reset_table(self):
        conn = self.factory()
        cur = conn.cursor()
        engine_clause = " ENGINE=InnoDB" if self.cfg["engine"] == "my" else ""
        cur.execute("DROP TABLE IF EXISTS doctors")
        cur.execute("CREATE TABLE doctors (name VARCHAR(20) PRIMARY KEY, "
                    f"on_call BOOLEAN NOT NULL){engine_clause}")
        cur.execute("INSERT INTO doctors VALUES ('Alice', TRUE), ('Bob', TRUE)")
        cur.close()
        conn.close()

    def final_count(self):
        conn = self.factory()
        cur = conn.cursor()
        cur.execute("SELECT name, on_call FROM doctors ORDER BY name")
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return rows

    # ---- gửi câu lệnh -------------------------------------------------
    def _handle(self, who, result, sql):
        status, payload, elapsed = result
        st = self.state[who]
        waited = f" (chờ {elapsed*1000:.0f} ms)" if elapsed >= self.args.block_threshold else ""
        if status == "ok":
            if sql == SQL_COUNT:
                st["count"] = payload[0][0]
                self.log(who, f"✔ {sql}  →  {st['count']}{waited}")
            else:
                self.log(who, f"✔ {sql}{waited}")
            return True
        kind = error_kind(payload)
        st["aborted"] = True
        st["why"] = kind or "error"
        self.log(who, f"✘ {sql}{waited}  →  {kind or 'LỖI'}: {short(payload)}")
        # Đưa phiên về trạng thái sạch (PostgreSQL bắt buộc ROLLBACK sau lỗi).
        self._exec_sync(who, "ROLLBACK", quiet=True)
        return False

    def _exec_sync(self, who, sql, quiet=False):
        s = self.sessions[who]
        s.q_in.put(sql)
        res = s.q_out.get()
        if not quiet:
            self._handle(who, res, sql)
        return res

    def collect(self, who, wait=None):
        """Lấy kết quả câu lệnh đang chờ của phiên `who` (nếu có)."""
        if who not in self.pending:
            return
        sql = self.pending[who]
        try:
            res = self.sessions[who].q_out.get(timeout=wait) if wait else \
                self.sessions[who].q_out.get_nowait()
        except queue.Empty:
            return
        del self.pending[who]
        self._handle(who, res, sql)

    def collect_others(self, who):
        time.sleep(0.2)  # cho DB kịp gỡ khóa / phát hiện deadlock sau bước vừa chạy
        for other in list(self.pending):
            if other != who:
                self.collect(other)

    def send(self, who, sql):
        # Không gửi tiếp cho phiên đang bị chặn: đợi câu trước xong đã.
        if who in self.pending:
            self.log(who, "… (phiên còn đang chờ câu lệnh trước)")
            self.collect(who, wait=self.args.lock_wait_timeout + 5)
            if self.state[who]["aborted"]:
                return
        s = self.sessions[who]
        s.q_in.put(sql)
        try:
            res = s.q_out.get(timeout=self.args.block_threshold)
            self._handle(who, res, sql)
        except queue.Empty:
            self.pending[who] = sql
            self.log(who, f"⏳ {sql}  →  ĐANG CHỜ KHÓA")
        self.collect_others(who)

    # ---- logic nghiệp vụ ----------------------------------------------
    def step(self, who, action):
        st = self.state[who]
        if st["aborted"]:
            return
        if action == "begin":
            for sql in self.cfg["begin"]:
                self.send(who, sql)
        elif action == "read":
            self.send(who, SQL_COUNT)
        elif action == "write":
            if who in self.pending:  # đợi kết quả đọc nếu đọc còn bị chặn
                self.collect(who, wait=self.args.lock_wait_timeout + 5)
                if st["aborted"]:
                    return
            if st["count"] is not None and st["count"] >= 2:
                self.send(who, SQL_OFF.format(name=DOCTOR[who]))
            else:
                self.log(who, f"· chỉ còn {st['count']} bác sĩ trực → {DOCTOR[who]} ở lại")
        elif action == "commit":
            for sql in self.cfg["commit"]:
                self.send(who, sql)
            if not st["aborted"] and who not in self.pending:
                st["committed"] = True

    def retry(self, who):
        for attempt in range(1, 4):
            self.log(who, f"↻ chạy lại toàn bộ giao dịch (lần {attempt})")
            self.state[who].update(count=None, aborted=False, why=None)
            for action in ("begin", "read", "write", "commit"):
                self.step(who, action)
                if who in self.pending:
                    self.collect(who, wait=self.args.lock_wait_timeout + 5)
            if not self.state[who]["aborted"]:
                self.state[who]["committed"] = True
                self.retries[who] = attempt
                return
        self.log(who, "✘ bỏ cuộc sau 3 lần chạy lại")

    # ---- chạy ------------------------------------------------------------
    def run(self):
        self.reset_table()
        for who in ("T1", "T2"):
            s = Session(who, self.factory)
            s.start()
            s.ready.wait()
            if s.connect_error:
                raise s.connect_error
            self.sessions[who] = s
            self.state[who] = dict(count=None, aborted=False, why=None, committed=False)
            for sql in self.cfg["setup"]:
                self._exec_sync(who, sql, quiet=True)

        self.t0 = time.perf_counter()
        for who, action in SCHEDULE:
            self.step(who, action)
        for who in list(self.pending):
            self.collect(who, wait=self.args.lock_wait_timeout + 5)

        aborted = {w: self.state[w]["why"] for w in ("T1", "T2") if self.state[w]["aborted"]}
        for who in aborted:
            self.retry(who)

        for s in self.sessions.values():
            s.stop()
        rows = self.final_count()
        on_call = sum(1 for _, oc in rows if oc)
        return dict(aborted=aborted, on_call=on_call, rows=rows, retries=dict(self.retries))


# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("configs", nargs="*", default=list(CONFIGS),
                   help=f"cấu hình cần chạy (mặc định: tất cả): {', '.join(CONFIGS)}")
    p.add_argument("--pg-dsn", default=os.environ.get(
        "PG_DSN", "host=localhost port=5432 user=postgres dbname=ssi_demo"))
    p.add_argument("--my-host", default=os.environ.get("MYSQL_HOST", "127.0.0.1"))
    p.add_argument("--my-port", type=int, default=int(os.environ.get("MYSQL_PORT", 3306)))
    p.add_argument("--my-user", default=os.environ.get("MYSQL_USER", "ssi"))
    p.add_argument("--my-password", default=os.environ.get("MYSQL_PWD", ""))
    p.add_argument("--my-db", default=os.environ.get("MYSQL_DB", "ssi_demo"))
    p.add_argument("--block-threshold", type=float, default=1.0,
                   help="sau bao nhiêu giây thì coi một câu lệnh là đang chờ khóa")
    p.add_argument("--lock-wait-timeout", type=int, default=10,
                   help="innodb_lock_wait_timeout (giây) cho các phiên MySQL")
    args = p.parse_args()

    unknown = [c for c in args.configs if c not in CONFIGS]
    if unknown:
        p.error(f"cấu hình không tồn tại: {unknown}")

    summary = []
    for name in args.configs:
        cfg = CONFIGS[name]
        print(f"\n=== {name}: {cfg['label']} ===")
        try:
            r = Runner(cfg, args).run()
        except Exception as e:  # noqa: BLE001
            print(f"  ! không chạy được: {short(e)}")
            summary.append((name, cfg["label"], "-", "-", "không chạy được"))
            continue
        verdict = "✅ giữ được ràng buộc" if r["on_call"] >= 1 else "❌ VI PHẠM: 0 bác sĩ trực"
        aborted = ", ".join(f"{w}: {why}" for w, why in r["aborted"].items()) or "không"
        print(f"  Kết quả cuối: {r['rows']}  →  {verdict}")
        summary.append((name, cfg["label"], aborted, str(r["on_call"]), verdict))

    print("\n=== Tóm tắt ===")
    print(f"{'cấu hình':<11} | {'giao dịch bị hủy':<34} | còn trực | kết luận")
    for name, _, aborted, on_call, verdict in summary:
        print(f"{name:<11} | {aborted:<34} | {on_call:^8} | {verdict}")


if __name__ == "__main__":
    sys.exit(main())
