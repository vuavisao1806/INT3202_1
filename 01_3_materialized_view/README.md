# 1.3 Materialized View

Tình huống chung là dashboard doanh thu của một cửa hàng trực tuyến: nối 4 bảng (khách hàng, sản phẩm,
đơn hàng, dòng hàng) rồi gom nhóm theo tháng, danh mục, tỉnh. Kết quả luôn có 3.840 dòng dù dữ liệu gốc
lớn đến đâu.

- 1.3.1 so View với Materialized View (MV) qua 3 kiểu đọc Q1, Q2, Q3, dữ liệu 0,5 / 1 / 2 / 4 triệu đơn.
- 1.3.2 so hai cách cập nhật MV: làm mới toàn bộ (`REFRESH`, gọi là A) và cập nhật tăng dần bằng pg_ivm
  (IMMV, gọi là B). Case 1: đơn lẻ đến liên tục. Case 2: nạp 20.000 đơn cuối ngày theo lô k đơn.

```
script/
  1_3_1_view_vs_mv/    01_schema_data.sql (sinh dữ liệu, tham số n_orders), 02_view_mv.sql,
                       bench_view_vs_mv.py, run_scaling.sh, chart_scaling.py
  1_3_2_cap_nhat_mv/   03_ivm_setup.sql, case1/ (pgbench), case2/ (nạp theo lô + vẽ hình)
  pgadmin_shots/       script Playwright chụp ảnh pgAdmin cho báo cáo
ket_qua/               log và json của lần đo dùng trong báo cáo
```

## Chạy

Mục này đo trên máy Linux có PostgreSQL 16 + pg_ivm cài thẳng (script gọi `su postgres` và pgbench
ở `/usr/lib/postgresql/16/bin`), kết nối `127.0.0.1`, user `postgres`, mật khẩu `pg`.

```bash
# 1.3.1: tạo mvlab_s05 / s1 / s4 và đo 5 lần mỗi cỡ (cỡ 2 triệu đơn là CSDL mvlab)
bash script/1_3_1_view_vs_mv/run_scaling.sh
python3 script/1_3_1_view_vs_mv/chart_scaling.py

# 1.3.2: CSDL mvlab 2 triệu đơn, tạo View / MV / IMMV trước
psql -d mvlab -f script/1_3_2_cap_nhat_mv/03_ivm_setup.sql
bash script/1_3_2_cap_nhat_mv/case1/run_case1.sh
psql -d mvlab -f script/1_3_2_cap_nhat_mv/case2/04_case2_stage.sql
python3 script/1_3_2_cap_nhat_mv/case2/bench_case2.py && python3 script/1_3_2_cap_nhat_mv/case2/chart_case2.py
```

## Kết quả chính

- Đọc qua View chậm dần gần tuyến tính theo dữ liệu, còn MV gần như không đổi. MV nhanh hơn View từ
  khoảng 350 lần (Q3, 0,5 triệu đơn) đến khoảng 8.000 lần (Q2, 4 triệu đơn).
- Một lần `REFRESH` tốn khoảng 1,02-1,05 lần một lần đọc Q1 qua View (4 triệu đơn: 18 giây), nên dashboard
  được mở từ 2 lần trở lên giữa hai lần làm mới là MV đã có lợi.
- Case 1: IMMV chỉ tốn thêm khoảng 2,1 ms mỗi đơn, còn làm mới sau mỗi đơn thì chậm hơn khoảng 3.000 lần.
  Nhưng khi ghi song song, các transaction phải chờ khóa trên IMMV: 2 phiên vẫn chỉ khoảng 355 đơn/giây
  (không có IMMV: 1.389 lên 3.302 đơn/giây).
- Case 2: với k = 1, B chậm hơn A khoảng 15 lần; từ k = 1.000 thì B nhanh hơn A khoảng 4 lần.
