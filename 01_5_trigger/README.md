# 1.5 Trigger trong PostgreSQL

- 1.5.1 kiểm tra bằng script các khác biệt về trigger giữa PostgreSQL và MySQL mà báo cáo nêu: ghi nhật
  ký 4 bảng (PG một hàm dùng chung, MySQL mỗi bảng mỗi thao tác một trigger), trigger `INSTEAD OF` trên
  view, trigger có chạy khi xóa dây chuyền theo khóa ngoại hay không, xóa cột đang được trigger dùng.
- 1.5.2 so trigger mức dòng (`FOR EACH ROW`) với trigger mức câu lệnh (`FOR EACH STATEMENT` + transition
  table), dựng lại ví dụ ghi nhật ký lệnh sửa hàng loạt của Laurenz Albe (Cybertec): bảng `upd` 100.000
  dòng, không chỉ mục, `UNLOGGED`, tắt autovacuum.

```
script/1_5_1/
  ket_noi.py, 01_tao_du_lieu.py        tạo CSDL trglab ở cả hai hệ (chép 1 triệu đơn từ fnlab_s1 của mục 1.4)
  04_kiem_tra_tinh_nang.py             kiểm các khác biệt trên CSDL nhỏ trgkt, dùng 05_nhat_ky_pg/mysql.sql
  06_dem_goi_trigger.py                đếm số lần trigger chạy
  07_thu_xoa_cot.py                    thử xóa cột đang được trigger dùng
  bien_the.py, 03_do.py                đo các cách đặt trigger (case study cũ, đã bỏ khỏi báo cáo)
script/1_5_2/
  do_152_gia_lap.py                    số liệu trong báo cáo (2 case, 20 vòng xen kẽ)
  tai_hien_cybertec.py, gia_lap_when.py  bản chạy riêng từng case
  bien_the_152.py, do_152.py           bản đầu trên bảng đơn hàng 1 triệu dòng
  tham_do/                             thử thêm trigger cập nhật bảng tổng hợp
ket_qua/1_5_1, ket_qua/1_5_2           json và log tương ứng
```

## Chạy

```bash
cd script/1_5_1
python 01_tao_du_lieu.py
python 04_kiem_tra_tinh_nang.py
python 06_dem_goi_trigger.py
python 07_thu_xoa_cot.py
cd ../1_5_2
python do_152_gia_lap.py 20 ket_qua_152_gia_lap.json 100000 20
```

## Kết quả chính

- Khi xóa đơn hàng và các dòng hàng bị xóa dây chuyền theo khóa ngoại, trigger trên bảng dòng hàng của
  PostgreSQL chạy đủ 3 lần, còn MySQL không chạy lần nào.
- 1.5.2 case 1 (mọi dòng bị sửa đều ghi nhật ký): mức câu lệnh làm câu `UPDATE` chậm thêm 50 ms, mức dòng
  chậm thêm 199 ms. Mức câu lệnh thắng ở cả 20 vòng.
- 1.5.2 case 2 (chỉ 5.000 trên 100.000 dòng thật sự đổi): mức dòng lọc trước bằng `WHEN` nên chỉ chậm thêm
  26 ms, mức câu lệnh phải nối hai transition table 100.000 dòng nên chậm thêm 117 ms.
