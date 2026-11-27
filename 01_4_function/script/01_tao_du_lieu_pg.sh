#!/bin/sh
# Sinh 3 CSDL fnlab_s05 / fnlab_s1 / fnlab_s2 (0,5 / 1 / 2 triệu đơn) trong container hqtcsdl-pg16,
# dùng lại script và seed của mục 1.3 (01_3_materialized_view/script/1_3_1_view_vs_mv/01_schema_data.sql).
set -e
export MSYS_NO_PATHCONV=1  # Git Bash tren Windows: khong doi duong dan /tmp
cd "$(dirname "$0")"
docker cp ../../01_3_materialized_view/script/1_3_1_view_vs_mv/01_schema_data.sql hqtcsdl-pg16:/tmp/01_schema_data.sql
docker cp 03_routines_pg.sql hqtcsdl-pg16:/tmp/03_routines_pg.sql
# Mặc định 3 cỡ ban đầu; có thể truyền danh sách khác, ví dụ: sh 01_tao_du_lieu_pg.sh fnlab_s5:5000000
DS=${*:-"fnlab_s05:500000 fnlab_s1:1000000 fnlab_s2:2000000"}
for pair in $DS; do
  db=${pair%%:*}; n=${pair##*:}
  echo "=== $db ($n đơn)"
  docker exec hqtcsdl-pg16 psql -U postgres -q -c "DROP DATABASE IF EXISTS $db" -c "CREATE DATABASE $db"
  start=$(date +%s)
  docker exec hqtcsdl-pg16 psql -U postgres -d $db -q -v n_orders=$n -f /tmp/01_schema_data.sql
  echo "thời gian sinh: $(( $(date +%s) - start )) s"
  docker exec hqtcsdl-pg16 psql -U postgres -d $db -q -f /tmp/03_routines_pg.sql
done
