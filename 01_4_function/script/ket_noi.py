"""Thông tin kết nối dùng chung cho các script mục 1.4.

PostgreSQL: container Docker hqtcsdl-pg16 (cổng 5433, mật khẩu thử nghiệm 'pg').
MySQL: đọc từ biến môi trường MYSQL_HOST, MYSQL_PORT, MYSQL_USER, MYSQL_PASSWORD.
"""
import json
import os

import psycopg2
import pymysql

KICH_THUOC = [("s05", 500_000), ("s1", 1_000_000), ("s2", 2_000_000)]
# Chọn cỡ khác qua biến môi trường, ví dụ FN_KICH_THUOC="s1:1000000,s2:2000000,s5:5000000,s10:10000000"
if os.environ.get("FN_KICH_THUOC"):
    KICH_THUOC = [(t.split(":")[0], int(t.split(":")[1])) for t in os.environ["FN_KICH_THUOC"].split(",")]


def pg(db):
    c = psycopg2.connect(host="127.0.0.1", port=5433, user="postgres", password="pg", dbname=db)
    c.autocommit = True
    return c


def _mysql_env():
    return {"MYSQL_HOST": os.environ.get("MYSQL_HOST", "127.0.0.1"), "MYSQL_PORT": os.environ.get("MYSQL_PORT", "3306"), "MYSQL_USER": os.environ.get("MYSQL_USER", "root"), "MYSQL_PASS": os.environ.get("MYSQL_PASSWORD", "")}


def mysql(db=None):
    e = _mysql_env()
    return pymysql.connect(host=e.get("MYSQL_HOST", "127.0.0.1"), port=int(e.get("MYSQL_PORT", 3306)),
                           user=e["MYSQL_USER"], password=e["MYSQL_PASS"], database=db,
                           charset="utf8mb4", autocommit=True, local_infile=False)
