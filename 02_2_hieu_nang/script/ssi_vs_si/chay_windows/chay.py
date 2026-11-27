"""Chạy các script của thư mục SSI_vs_SI (bản chép trong goc/) trên máy Windows.

    python chay.py demo [cấu hình ...]            goc/demo_anomaly/write_skew.py
    python chay.py sibench [tham số ...]          goc/sibench/sibench.py
    python chay.py smallbank load|run|drop ...    goc/smallbank/smallbank.py
    python chay.py dbt2pp load|run|drop ...       goc/dbt2pp/dbt2pp.py
    python chay.py ticket load|run|drop ...       goc/ticket/ticket.py

Cần PYTHONUTF8=1 (script in và ghi tiếng Việt).

Máy chủ:
  PostgreSQL 16, container hqtcsdl-pg16 (127.0.0.1:5433, mật khẩu thử nghiệm 'pg').
  MySQL cài trên Windows; thông tin đăng nhập đọc từ biến môi trường MYSQL_HOST, MYSQL_PORT,
  MYSQL_USER, MYSQL_PASSWORD.
Khác với máy của nhóm:
  - Không có tmpfs: dữ liệu nằm trên đĩa, nên luôn thêm --allow-disk.
  - psycopg 3 được thay bằng shim/psycopg.py chạy trên psycopg2 có sẵn.
  - Mọi kết nối MySQL đặt SET SESSION sql_log_bin = 0, tương đương instance tmpfs của nhóm
    (mysqld --disable-log-bin) mà không đổi cấu hình toàn cục của server.
"""
import importlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "shim"))

# Chạy cả ở tiến trình chính lẫn tiến trình worker (spawn nạp lại module này dưới tên __mp_main__).
import pymysql  # noqa: E402

_goc_connect = pymysql.connect


def _connect(*a, **k):
    c = _goc_connect(*a, **k)
    with c.cursor() as cur:
        cur.execute("SET SESSION sql_log_bin = 0")
    return c


pymysql.connect = _connect

MODULES = {
    "demo": ("demo_anomaly", "write_skew"),
    "sibench": ("sibench", "sibench"),
    "smallbank": ("smallbank", "smallbank"),
    "dbt2pp": ("dbt2pp", "dbt2pp"),
    "ticket": ("ticket", "ticket"),
}
PG = "host=127.0.0.1 port=5433 user=postgres"


def tao_ssi_demo():
    import psycopg2
    c = psycopg2.connect(PG + " dbname=postgres")
    c.autocommit = True
    cur = c.cursor()
    cur.execute("SELECT 1 FROM pg_database WHERE datname = 'ssi_demo'")
    if not cur.fetchone():
        cur.execute("CREATE DATABASE ssi_demo")
    c.close()
    m = pymysql.connect(host=os.environ["MYSQL_HOST"], port=int(os.environ["MYSQL_PORT"]),
                        user=os.environ["MYSQL_USER"], password=os.environ["MYSQL_PWD"], autocommit=True)
    m.cursor().execute("CREATE DATABASE IF NOT EXISTS ssi_demo")
    m.close()


def main():
    if not sys.flags.utf8_mode:
        raise SystemExit("Cần đặt biến môi trường PYTHONUTF8=1")
    exp, rest = sys.argv[1], sys.argv[2:]
    folder, mod = MODULES[exp]
    e = {"MYSQL_HOST": os.environ.get("MYSQL_HOST", "127.0.0.1"), "MYSQL_PORT": os.environ.get("MYSQL_PORT", "3306"), "MYSQL_USER": os.environ.get("MYSQL_USER", "root"), "MYSQL_PASS": os.environ.get("MYSQL_PASSWORD", "")}
    host, port, user = e.get("MYSQL_HOST", "127.0.0.1"), str(e.get("MYSQL_PORT", 3306)), e["MYSQL_USER"]
    os.environ.update(MYSQL_PWD=e["MYSQL_PASS"], MYSQL_HOST=host, MYSQL_PORT=port, MYSQL_USER=user,
                      MYSQL_DB="ssi_demo", PGPASSWORD="pg")
    if exp in ("demo", "sibench"):
        os.environ["PG_DSN"] = PG + " dbname=ssi_demo"
        tao_ssi_demo()
        argv = rest
    else:
        os.environ["PG_DSN"] = PG
        argv = ["--my-host", host, "--my-port", port, "--my-user", user, "--allow-disk"] + rest
    sys.path.insert(0, os.path.join(HERE, "goc", folder))
    m = importlib.import_module(mod)
    sys.argv = [mod + ".py"] + argv
    return m.main()


if __name__ == "__main__":
    sys.exit(main())
