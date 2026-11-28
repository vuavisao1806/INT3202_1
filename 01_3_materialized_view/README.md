# 1.3 Materialized View

Case study: một hệ thống thương mại điện tử cần xem tổng doanh thu các đơn đã hoàn thành (`completed`)
trong ngày hôm qua của 34 tỉnh, thành phố. Dữ liệu của ngày đó không còn thay đổi. CSDL gồm 3 bảng
`provinces`, `users`, `orders` trong schema `revenue_lab`. Cùng một truy vấn được đặt trong View
`v_revenue` và Materialized View (MV) `mv_revenue`.

Thí nghiệm dùng 4 quy mô: 5, 10, 15 và 20 triệu đơn, với 100.000 người dùng và đơn rải đều trên 5 ngày.
Mỗi quy mô đo xen kẽ 10 lần đọc View với 10 lần đọc MV, và 10 lần `REFRESH MATERIALIZED VIEW` với 10 lần
chạy View, rồi lấy trung vị. Trước khi đo có một lượt làm nóng, không tính vào kết quả. Thí nghiệm chạy
trên PostgreSQL 18.

```
script/
  01_setup.sql          dựng schema revenue_lab, sinh dữ liệu, tạo View và MV (XÓA bộ dữ liệu cũ)
  02_benchmark_csv.sql  đo đọc View và MV bằng EXPLAIN ANALYZE, ghi view_vs_mv_<quy mô>.csv
  03_single_run.sql     chạy tay từng khối trên pgAdmin: kế hoạch thực thi, kiểm tra View = MV, REFRESH
  04_refresh_csv.sql    đo REFRESH và View bằng thời gian đồng hồ, ghi refresh_vs_view_<quy mô>.csv
  run_lab.sh            chạy 01, 02, 04 cho một quy mô
  run_scales.sh         chạy 01, 02, 04, 03 cho nhiều quy mô
ket_qua/
  view_vs_mv_{5,10,15,20}m.csv        thời gian (ms) và số trang đọc của từng lần đọc View, MV
  refresh_vs_view_{5,10,15,20}m.csv   thời gian (ms) của từng lần REFRESH và chạy View
figures/
  view_mv_refresh.pdf   trung vị thời gian của View, MV và REFRESH theo quy mô
```

## Chạy

Kết nối PostgreSQL lấy từ các biến chuẩn của psql (`PGHOST`, `PGPORT`, `PGUSER`, ...).

```bash
cd script
OUT_DIR=../ket_qua ./run_scales.sh ten_database 5000000 10000000 15000000 20000000
```

Chạy tay: chạy `01_setup.sql` trong Query Tool của pgAdmin, sau đó chạy lần lượt từng khối `01`-`05`
trong `03_single_run.sql`.

## Kết quả

Thí nghiệm được thực hiện trên máy tính hệ điều hành Ubuntu, vi xử lý Intel Core i5-12500H (2.50 GHz),
16 GB RAM và PostgreSQL 18.

| Thao tác (ms) | 5 triệu | 10 triệu | 15 triệu | 20 triệu |
|---|---|---|---|---|
| View | 97,690 | 173,077 | 258,217 | 769,684 |
| MV | 0,014 | 0,043 | 0,030 | 0,062 |
| REFRESH | 88,114 | 162,313 | 323,269 | 616,552 |

- **Đọc:** thời gian đọc View tăng theo số đơn và bằng khoảng 7.000 lần thời gian đọc MV ở 5 triệu đơn,
  12.000 lần ở 20 triệu đơn. Đọc MV gần như không đổi (1 trang dữ liệu), vì kết quả đã được lưu sẵn. View
  chậm hơn MV ở cả 10/10 lượt đo của mọi quy mô.
- **REFRESH:** một lần làm mới toàn bộ tốn gần bằng một lần chạy View (0,97-1,13 lần).
- Báo cáo chỉ cần số liệu của ngày hôm qua, nên chỉ cần REFRESH mỗi ngày một lần, và MV có lợi ngay từ
  lượt đọc thứ hai. Nếu phải làm mới thường xuyên, chẳng hạn sau mỗi sự kiện, thì làm mới toàn bộ không có
  nhiều lợi thế so với View.
