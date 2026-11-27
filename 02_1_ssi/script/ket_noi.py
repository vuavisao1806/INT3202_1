"""Thông tin kết nối dùng chung cho các script Phần II (SSI và Locking).

PostgreSQL: container Docker hqtcsdl-pg16 (cổng 5433, mật khẩu thử nghiệm 'pg').
MySQL: đọc từ biến môi trường MYSQL_HOST, MYSQL_PORT, MYSQL_USER, MYSQL_PASSWORD.
"""
import json
import os

import psycopg2
import pymysql


def pg(db="ssilab"):
    c = psycopg2.connect(host="127.0.0.1", port=5433, user="postgres", password="pg", dbname=db)
    c.autocommit = True
    return c


def mysql(db="ssilab"):
    e = {"MYSQL_HOST": os.environ.get("MYSQL_HOST", "127.0.0.1"), "MYSQL_PORT": os.environ.get("MYSQL_PORT", "3306"), "MYSQL_USER": os.environ.get("MYSQL_USER", "root"), "MYSQL_PASS": os.environ.get("MYSQL_PASSWORD", "")}
    return pymysql.connect(host=e.get("MYSQL_HOST", "127.0.0.1"), port=int(e.get("MYSQL_PORT", 3306)),
                           user=e["MYSQL_USER"], password=e["MYSQL_PASS"], database=db,
                           charset="utf8mb4", autocommit=True, local_infile=False)


def tao_csdl():
    """Tạo CSDL ssilab ở cả hai hệ nếu chưa có."""
    c = pg("postgres")
    cur = c.cursor()
    cur.execute("SELECT 1 FROM pg_database WHERE datname = 'ssilab'")
    if not cur.fetchone():
        cur.execute("CREATE DATABASE ssilab")
    c.close()
    m = mysql("mysql")
    m.cursor().execute("CREATE DATABASE IF NOT EXISTS ssilab")
    m.close()
