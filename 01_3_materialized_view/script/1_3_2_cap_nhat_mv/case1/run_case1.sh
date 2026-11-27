#!/bin/bash
# Case 1: đơn hàng nhỏ đến liên tục. Mỗi lần chạy 60 giây.
set -e
cd "$(dirname "$0")"
PGB=/usr/lib/postgresql/16/bin/pgbench
psqlc() { su postgres -c "psql -d mvlab -qAt -c \"$1\""; }
IMMV_DEF=$(sed -n "/create_immv('immv_dt', \\\$\\\$/,/^\\\$\\\$);/p" ../03_ivm_setup.sql)
run() {  # tên, số client, file
  su postgres -c "$PGB -n -T 60 -c $2 -j $2 -r -f $3 mvlab" > "pgb_$1.txt" 2>&1
  echo "== $1"; grep -E "tps|latency average|latency stddev|number of transactions actually" "pgb_$1.txt"
}
# Không có IMMV: chỉ ghi dữ liệu (cũng là chi phí ghi của chiến lược A làm mới theo lịch)
psqlc "DROP TABLE IF EXISTS immv_dt"
psqlc "CHECKPOINT"
run baseline_c1 1 order.sql
run baseline_c2 2 order.sql
# Chiến lược B: tạo lại IMMV rồi đo
su postgres -c "psql -d mvlab -q" <<SQL
$IMMV_DEF
ANALYZE immv_dt;
CHECKPOINT;
SQL
run immv_c1 1 order.sql
run immv_c2 2 order.sql
# Chiến lược A, làm mới sau mỗi đơn (chỉ chạy 5 giao dịch vì rất chậm)
psqlc "DROP TABLE IF EXISTS immv_dt"
su postgres -c "$PGB -n -t 5 -c 1 -r -f order_refresh.sql mvlab" > pgb_refresh_each.txt 2>&1
echo "== refresh_each"; grep -E "tps|latency average|number of transactions actually" pgb_refresh_each.txt
echo CASE1_DONE
