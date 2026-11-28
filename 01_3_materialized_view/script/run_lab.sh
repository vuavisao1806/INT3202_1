#!/usr/bin/env bash
set -euo pipefail
if (( $# != 3 )); then
    echo "Cách chạy: bash run_lab.sh SO_DON SO_NGUOI_DUNG SO_NGAY" >&2
    exit 2
fi
for value in "$@"; do
    if [[ ! $value =~ ^[1-9][0-9]{0,9}$ ]] || (( value > 2147483647 )); then
        echo "Tham số phải là số nguyên từ 1 đến 2147483647." >&2
        exit 2
    fi
done
cd -- "$(dirname -- "$0")"
for sql in '01_setup.sql' 02_benchmark_csv.sql 04_refresh_csv.sql; do
    [[ -r $sql ]] || { echo "Thiếu file: $sql" >&2; exit 1; }
done
conn=(psql -X -h "${PGHOST:-localhost}" -U "${PGUSER:-postgres}" -d "${PGDATABASE:-postgres}" -v ON_ERROR_STOP=1)
options="${PGOPTIONS:-} -c lab.n_orders=$1 -c lab.n_users=$2 -c lab.history_days=$3"
suffix="${1}orders"
if (( $1 % 1000000 == 0 )); then
    suffix="$(( $1 / 1000000 ))m"
fi
# psql chạy các file theo thứ tự trong cùng một kết nối.
PGOPTIONS="$options" "${conn[@]}" \
    -f '01_setup.sql' \
    -c "\\set out view_vs_mv_${suffix}.csv" -f 02_benchmark_csv.sql \
    -c "\\set out refresh_vs_view_${suffix}.csv" -f 04_refresh_csv.sql
