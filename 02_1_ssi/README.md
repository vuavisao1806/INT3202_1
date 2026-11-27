# 2.1 Cơ chế Serializable snapshot isolation

Demo các bất thường mà snapshot isolation (SI) để lọt và cách mỗi hệ chặn chúng. Mỗi kịch bản chạy ở 4
cấu hình: PostgreSQL REPEATABLE READ (chính là SI), PostgreSQL SERIALIZABLE (SSI), MySQL REPEATABLE READ
và MySQL SERIALIZABLE (dùng khóa).

- Write skew "bác sĩ trực": luôn phải còn ít nhất 1 bác sĩ trực. Hai transaction cùng đếm thấy 2 người
  trực, rồi mỗi bên cho một người khác nhau nghỉ.
- Bất thường do transaction chỉ đọc (Fekete và cộng sự, 2004): báo cáo tổng tiền của một lô đã đóng
  trong khi vẫn có biên lai được thêm vào lô đó.

```
script/
  ket_noi.py, 01_demo_bat_thuong.py   chạy cả 2 kịch bản ở 4 cấu hình, in diễn biến từng bước
  demo_anomaly/                       bản của thành viên khác: write_skew.py và file SQL để chạy tay
                                      trên pgAdmin / MySQL Workbench (có README riêng)
ket_qua/
  01_demo_bat_thuong.log, ket_qua_demo.json
  demo_anomaly_chay_lai_windows.txt   chạy lại demo_anomaly trên máy Windows
```

## Chạy

```bash
cd script
python 01_demo_bat_thuong.py ket_qua_demo.json
```

## Kết quả

| Cấu hình | Write skew | Bất thường chỉ đọc |
|---|---|---|
| PostgreSQL REPEATABLE READ | lọt, còn 0 bác sĩ trực | lọt, báo cáo ra 300 nhưng lô cuối cùng là 350 |
| PostgreSQL SERIALIZABLE | chặn, một transaction bị hủy với lỗi 40001 | chặn, transaction thêm biên lai bị hủy (40001) |
| MySQL REPEATABLE READ | lọt, còn 0 bác sĩ trực | lọt |
| MySQL SERIALIZABLE | chặn, một transaction bị deadlock 1213 | chặn bằng cách bắt báo cáo chờ khóa (khoảng 4 s) |

PostgreSQL không bắt ai chờ mà để các transaction chạy rồi hủy một bên khi phát hiện vòng phụ thuộc.
MySQL biến lệnh đọc thành khóa chia sẻ nên các bên phải chờ nhau, có lúc thành deadlock. Bản của thành
viên khác cho cùng kết luận, và còn cho thấy MySQL SERIALIZABLE ở chế độ autocommit thì write skew vẫn lọt.
