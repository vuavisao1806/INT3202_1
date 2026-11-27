#!/bin/bash
# Chạy lặp thí nghiệm 1.3.1 với nhiều kích thước dữ liệu
set -e
cd "$(dirname "$0")"
for spec in "mvlab_s05:500000" "mvlab_s1:1000000" "mvlab_s4:4000000"; do
  db=${spec%%:*}; n=${spec##*:}
  echo "=== $db ($n orders) ==="
  su postgres -c "psql -qc 'DROP DATABASE IF EXISTS $db' -c 'CREATE DATABASE $db'"
  su postgres -c "psql -q -d $db -v n_orders=$n -f $PWD/01_schema_data.sql" > /dev/null
  su postgres -c "psql -q -d $db -f $PWD/02_view_mv.sql" > /dev/null
  python3 bench_view_vs_mv.py "$db" 5
done
echo ALL_DONE
