Q2 = """-- Top 5 danh mục có doanh thu cao nhất năm 2025 (đọc qua {kind})
SELECT danh_muc, sum(doanh_thu) AS doanh_thu_2025
FROM {src}
WHERE thang >= DATE '2025-01-01'
GROUP BY danh_muc
ORDER BY doanh_thu_2025 DESC
LIMIT 5;"""
