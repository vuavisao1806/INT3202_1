#!/usr/bin/env bash
# Dựng instance PostgreSQL / MySQL riêng, toàn bộ dữ liệu (kể cả WAL / redo log)
# nằm trên tmpfs, giống cấu hình "in-memory tmpfs" của Ports & Grittner (2012) §8.1.
#
#   ./tmpfs_db.sh start  [pg|my|all]   khởi tạo (nếu chưa có) rồi chạy
#   ./tmpfs_db.sh stop   [pg|my|all]
#   ./tmpfs_db.sh status [pg|my|all]
#   ./tmpfs_db.sh destroy [pg|my|all]  dừng và XÓA dữ liệu trên tmpfs
#
# Không đụng tới server PostgreSQL / MySQL chính của máy:
#   PostgreSQL tmpfs: 127.0.0.1:5433, user postgres, trust (chỉ nghe localhost)
#   MySQL tmpfs:      127.0.0.1:3307, user ssi, mật khẩu rỗng
# PostgreSQL chạy với log_min_messages=log: không ghi từng lỗi 40001 vào pg.log
# (một lượt SIBench sinh ~13 triệu dòng, 4,5 GB, nằm ngay trên tmpfs = RAM).
# Dữ liệu mất khi tắt máy. Trang tmpfs vẫn có thể bị đẩy ra swap nếu thiếu RAM.
set -euo pipefail

BASE=${TMPFS_BASE:-/dev/shm/ssi_bench}
PG_BIN=${PG_BIN:-/usr/lib/postgresql/18/bin}
PG_PORT=${PG_TMPFS_PORT:-5433}
MY_PORT=${MY_TMPFS_PORT:-3307}
MYSQLD=${MYSQLD:-/usr/sbin/mysqld}
DB=ssi_demo

cmd=${1:-status}
target=${2:-all}

check_tmpfs() {
  mkdir -p "$BASE"
  local fs
  fs=$(findmnt -no FSTYPE --target "$BASE")
  if [[ "$fs" != "tmpfs" ]]; then
    echo "LỖI: $BASE nằm trên '$fs', không phải tmpfs" >&2
    exit 1
  fi
}

# ------------------------------- PostgreSQL ---------------------------------
pg_start() {
  check_tmpfs
  local d="$BASE/pg"
  if [[ ! -f "$d/PG_VERSION" ]]; then
    echo "[pg] initdb $d"
    "$PG_BIN/initdb" -D "$d" -U postgres --auth=trust -E UTF8 --no-locale >"$BASE/pg_initdb.log"
  fi
  if "$PG_BIN/pg_ctl" -D "$d" status >/dev/null 2>&1; then
    echo "[pg] đã chạy sẵn"
  else
    "$PG_BIN/pg_ctl" -D "$d" -l "$BASE/pg.log" -w \
      -o "-p $PG_PORT -c listen_addresses=127.0.0.1 -k $BASE -c log_min_messages=log" start >/dev/null
    echo "[pg] đã chạy trên 127.0.0.1:$PG_PORT"
  fi
  "$PG_BIN/psql" -h 127.0.0.1 -p "$PG_PORT" -U postgres -d postgres -Atqc \
    "SELECT 1 FROM pg_database WHERE datname = '$DB'" | grep -q 1 ||
    "$PG_BIN/createdb" -h 127.0.0.1 -p "$PG_PORT" -U postgres "$DB"
  echo "[pg] DSN: host=127.0.0.1 port=$PG_PORT user=postgres dbname=$DB"
}
pg_stop()   { [[ -d "$BASE/pg" ]] && "$PG_BIN/pg_ctl" -D "$BASE/pg" -m fast -w stop || true; }
pg_status() {
  if [[ -d "$BASE/pg" ]] && "$PG_BIN/pg_ctl" -D "$BASE/pg" status >/dev/null 2>&1; then
    echo "[pg] đang chạy, data_directory=$BASE/pg ($(du -sh "$BASE/pg" | cut -f1))"
  else
    echo "[pg] không chạy"
  fi
}

# --------------------------------- MySQL ------------------------------------
my_start() {
  check_tmpfs
  if [[ ! -x "$MYSQLD" ]]; then
    echo "[my] không thấy $MYSQLD (chưa cài mysql-server?)" >&2
    return 1
  fi
  local d="$BASE/my"
  if [[ ! -d "$d/mysql" ]]; then
    echo "[my] mysqld --initialize-insecure $d"
    "$MYSQLD" --no-defaults --initialize-insecure --datadir="$d" \
      --log-error="$BASE/my_init.err"
  fi
  if [[ -S "$BASE/my.sock" ]] && mysqladmin --socket="$BASE/my.sock" -uroot ping >/dev/null 2>&1; then
    echo "[my] đã chạy sẵn"
  else
    # --disable-log-bin: binlog (phục vụ replication) bật mặc định từ MySQL 8 và thêm
    # một lần ghi/fsync mỗi commit; PostgreSQL không có tương đương -> tắt để so công bằng.
    "$MYSQLD" --no-defaults --daemonize --datadir="$d" --port="$MY_PORT" \
      --bind-address=127.0.0.1 --socket="$BASE/my.sock" --mysqlx=OFF --disable-log-bin \
      --pid-file="$BASE/my.pid" --log-error="$BASE/my.err" >/dev/null
    echo "[my] đã chạy trên 127.0.0.1:$MY_PORT"
  fi
  mysql --socket="$BASE/my.sock" -uroot -e "
    CREATE DATABASE IF NOT EXISTS $DB;
    CREATE USER IF NOT EXISTS 'ssi'@'127.0.0.1' IDENTIFIED BY '';
    CREATE USER IF NOT EXISTS 'ssi'@'localhost' IDENTIFIED BY '';
    GRANT ALL ON $DB.* TO 'ssi'@'127.0.0.1';
    GRANT ALL ON $DB.* TO 'ssi'@'localhost';
    -- DBT-2++ (../dbt2pp): database tpcc_base (dữ liệu gốc) và tpcc_run (bản sao mỗi lượt)
    GRANT ALL ON \`tpcc\\_%\`.* TO 'ssi'@'127.0.0.1', 'ssi'@'localhost';
    -- SmallBank (../smallbank): database smallbank_base và smallbank_run
    GRANT ALL ON \`smallbank\\_%\`.* TO 'ssi'@'127.0.0.1', 'ssi'@'localhost';
    -- Bán vé (../ticket): database ticket_base và ticket_run
    GRANT ALL ON \`ticket\\_%\`.* TO 'ssi'@'127.0.0.1', 'ssi'@'localhost';
    GRANT PROCESS ON *.* TO 'ssi'@'127.0.0.1';
    GRANT PROCESS ON *.* TO 'ssi'@'localhost';
    -- quan sát khóa trong file Workbench: performance_schema.data_locks, sys.innodb_lock_waits
    GRANT SELECT ON performance_schema.* TO 'ssi'@'127.0.0.1', 'ssi'@'localhost';
    GRANT SELECT, EXECUTE ON sys.* TO 'ssi'@'127.0.0.1', 'ssi'@'localhost';"
  echo "[my] host=127.0.0.1 port=$MY_PORT user=ssi password='' db=$DB"
}
my_stop() {
  if [[ -S "$BASE/my.sock" ]]; then
    mysqladmin --socket="$BASE/my.sock" -uroot shutdown || true
  fi
}
my_status() {
  if [[ -S "$BASE/my.sock" ]] && mysqladmin --socket="$BASE/my.sock" -uroot ping >/dev/null 2>&1; then
    echo "[my] đang chạy, datadir=$BASE/my ($(du -sh "$BASE/my" | cut -f1))"
  else
    echo "[my] không chạy"
  fi
}

run() {
  local action=$1
  case "$target" in
    pg) "pg_$action" ;;
    my) "my_$action" ;;
    all) "pg_$action"; "my_$action" || true ;;
    *) echo "target phải là pg | my | all" >&2; exit 2 ;;
  esac
}

case "$cmd" in
  start) run start ;;
  stop) run stop ;;
  status) run status ;;
  destroy)
    run stop
    case "$target" in
      pg) rm -rf "$BASE/pg" "$BASE"/pg*.log ;;
      my) rm -rf "$BASE/my" "$BASE"/my* ;;
      all) rm -rf "$BASE" ;;
    esac
    echo "đã xóa dữ liệu tmpfs ($target)"
    ;;
  *) echo "dùng: $0 start|stop|status|destroy [pg|my|all]" >&2; exit 2 ;;
esac
