#!/usr/bin/env bash
# Chạy toàn bộ thí nghiệm cho nhiều quy mô.
#
#   ./run_scales.sh ten_database 5000000 10000000 15000000 20000000
#
# Tuỳ chọn qua biến môi trường:
#   N_USERS=100000 HISTORY_DAYS=5   tham số dữ liệu, giống nhau cho mọi quy mô
#   OUT_DIR=results                 thư mục chứa CSV và file kết quả 03
#   SKIP_SINGLE_RUN=1               bỏ qua 03_single_run.sql
# Kết nối PostgreSQL dùng biến chuẩn của psql (PGHOST, PGPORT, PGUSER, ...).
#
# Mỗi quy mô: 01 dựng lại dữ liệu (XOÁ bộ cũ) -> 02 đo đọc -> 04 đo REFRESH -> 03.
# File ra mang hậu tố quy mô, vd. view_vs_mv_5m.csv, refresh_vs_view_5m.csv.
set -euo pipefail

if [ $# -lt 2 ]; then
    sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
fi

db=$1; shift
here=$(cd "$(dirname "$0")" && pwd)
n_users=${N_USERS:-100000}
history_days=${HISTORY_DAYS:-5}
out_dir=${OUT_DIR:-results}
mkdir -p "$out_dir"
cd "$out_dir"

label() {  # 5000000 -> 5m, 500000 -> 500k
    if (( $1 % 1000000 == 0 )); then echo "$(( $1 / 1000000 ))m"
    elif (( $1 % 1000 == 0 )); then echo "$(( $1 / 1000 ))k"
    else echo "$1"; fi
}

for n in "$@"; do
    [[ $n =~ ^[1-9][0-9]*$ ]] || { echo "Quy mô không hợp lệ: $n" >&2; exit 1; }
    tag=$(label "$n")
    echo "=== $tag: n_orders=$n, n_users=$n_users, history_days=$history_days"

    PGOPTIONS="${PGOPTIONS:-} -c lab.n_orders=$n -c lab.n_users=$n_users -c lab.history_days=$history_days" \
        psql -X -q -d "$db" -v ON_ERROR_STOP=1 -f "$here/01_setup.sql"
    psql -X -q -d "$db" -v out="view_vs_mv_$tag.csv" -f "$here/02_benchmark_csv.sql" > /dev/null
    psql -X -q -d "$db" -v out="refresh_vs_view_$tag.csv" -f "$here/04_refresh_csv.sql" > /dev/null
    if [ "${SKIP_SINGLE_RUN:-0}" != 1 ]; then
        psql -X -d "$db" -f "$here/03_single_run.sql" > "single_run_$tag.txt" 2>&1
    fi

    echo "    xong: view_vs_mv_$tag.csv, refresh_vs_view_$tag.csv"
done

echo "Kết quả nằm trong $(pwd)"
