# 1.4 Function trong PostgreSQL

Bài toán: mỗi tháng lấy 10 khách chi tiêu nhiều nhất ở từng tỉnh. Phần "chi tiêu của từng khách trong
một kỳ" được đóng gói theo 4 cách để so: câu SQL viết thẳng, hàm trả về bảng viết bằng SQL, hàm viết bằng
PL/pgSQL, và procedure ghi kết quả vào bảng tạm. Có thêm một phép đo đối chứng hàm SQL khai báo
`PARALLEL SAFE` và không khai báo. Dữ liệu là một cửa hàng trực tuyến giả lập (200.000 khách hàng ở 8
tỉnh, thành phố, 5.000 sản phẩm, đơn hàng năm 2024-2025, mỗi đơn 1-5 dòng), cỡ 1 / 2 / 5 / 10 triệu đơn.

```
script/
  ket_noi.py               thông tin kết nối (PG container 5433, MySQL lấy từ biến môi trường)
  01_schema_data.sql       tạo bảng và sinh dữ liệu ngẫu nhiên (tham số n_orders)
  01_tao_du_lieu_pg.sh     tạo các CSDL fnlab_* trong container hqtcsdl-pg16 bằng 01_schema_data.sql
  02_nap_mysql.py          chép cùng dữ liệu sang MySQL (cần sửa thư mục secure_file_priv cho đúng máy)
  03_routines_pg.sql       hàm SQL, hàm PL/pgSQL, procedure bên PostgreSQL
  04_routines_mysql.sql    procedure bên MySQL
  05_do.py                 đo các cách viết, nhiều vòng, lấy trung vị
  07_do_parallel_safe.py   đo hàm SQL PARALLEL UNSAFE và PARALLEL SAFE xen kẽ 30 vòng
ket_qua/                   json và log của lần đo trong báo cáo
```

## Chạy

```bash
cd script
sh 01_tao_du_lieu_pg.sh fnlab_s1:1000000 fnlab_s2:2000000 fnlab_s5:5000000 fnlab_s10:10000000
FN_KICH_THUOC="s1:1000000,s2:2000000,s5:5000000,s10:10000000" python 05_do.py 30 Q1 ket_qua_q1_pg30_lon.json pg
python 07_do_parallel_safe.py ket_qua_parallel_safe_lon.json
```

## Kết quả chính

- Hàm SQL nhanh ngang câu viết thẳng (chênh khoảng 1%) vì được inline vào truy vấn ngoài và vẫn chạy song
  song.
- Nếu hàm không khai báo `PARALLEL SAFE` thì truy vấn bị ép chạy tuần tự, chậm hơn 1,6-2,1 lần (10 triệu
  đơn: 1,04 s so với 0,50 s).
- Hàm PL/pgSQL chậm hơn hàm SQL 2,5-2,7 lần, procedure chậm hơn 3,0-3,6 lần (10 triệu đơn: 1,85 s so với
  0,51 s) vì phải tính cho mọi khách rồi ghi xuống bảng tạm.
