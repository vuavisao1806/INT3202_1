-- ============================================================================
-- SSI03 | TPC-C++ CREDIT CHECK vs NEW ORDER | MySQL 8.4+ / InnoDB (Workbench)
-- Verified step by step on MySQL 26.10.0 (tmpfs instance, 2026-11-27).
-- Connection used by the lab: 127.0.0.1:3307, user ssi, empty password
--   (started with sibench/tmpfs_db.sh start my).
-- Sources: Cahill (2009) PhD thesis, Section 5.3.2 Figure 5.1 (Credit Check)
--          and Section 5.3.3 (the simplest cycle: Credit Check <-> New Order);
--          Ports & Grittner (2012), Section 8.2 (DBT-2++).
-- Automated equivalent (full benchmark): dbt2pp.py run my-rr my-ser
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then Ctrl+Shift+Enter / lightning icon).
-- Two-session labs require TWO DISTINCT CONNECTIONS (Session A and Session B):
--   Workbench Home -> click the same connection tile TWICE (two connection
--   tabs). Verify with CONNECTION_ID(): the two numbers MUST differ.
-- Optional Session C (third connection) is an observer for lock tables.
-- While a statement waits for a lock, that Workbench tab shows "Running...".
--
-- Mini TPC-C: only the four tables and the columns that Credit Check and the
-- relevant part of New Order touch. ONE customer:
--   c_balance = 900 (delivered, unpaid), c_credit_lim = 1000, c_credit = 'BC'
--   and NO undelivered order yet.
-- Session A = Credit Check (Figure 5.1):
--   read c_balance + c_credit_lim, sum the customer's undelivered orders,
--   set c_credit = 'BC' if c_balance + new-order total > c_credit_lim else 'GC'.
-- Session B = New Order for the same customer: reads c_credit (TPC-C shows it
--   on the terminal) and inserts a $200 order (orders + new_order + order_line).
-- Serial outcomes:
--   A then B : A writes 'GC' (900 <= 1000); B then READS 'GC'.
--   B then A : A sees 900 + 200 = 1100 > 1000 and writes 'BC'.
-- Non-serializable outcome: B READ 'BC' AND final c_credit = 'GC' while the
--   outstanding total is 1100 > 1000 -> matches neither serial order.
-- Sections: 00 -> 00R -> A (REPEATABLE READ) -> 00R -> B (SERIALIZABLE).
-- ============================================================================

-- ====================== SECTION 00: SETUP (ONCE) ===========================
CREATE DATABASE IF NOT EXISTS ssi_demo;
USE ssi_demo;
SELECT VERSION() AS mysql_version;
SHOW VARIABLES LIKE 'innodb_deadlock_detect';       -- EXPECT: ON

-- ============ SECTION 00R: RESET (ONE SESSION; before EVERY section) ========
USE ssi_demo;
DROP TABLE IF EXISTS order_line, new_order, orders, customer;
CREATE TABLE customer (
  c_w_id INT, c_d_id INT, c_id INT,
  c_credit CHAR(2), c_credit_lim DECIMAL(12,2), c_balance DECIMAL(12,2),
  PRIMARY KEY (c_w_id, c_d_id, c_id)) ENGINE=InnoDB;
CREATE TABLE orders (
  o_w_id INT, o_d_id INT, o_id INT, o_c_id INT, o_carrier_id INT,
  PRIMARY KEY (o_w_id, o_d_id, o_id),
  INDEX idx_orders_customer (o_w_id, o_d_id, o_c_id, o_id)) ENGINE=InnoDB;
CREATE TABLE new_order (
  no_w_id INT, no_d_id INT, no_o_id INT,
  PRIMARY KEY (no_w_id, no_d_id, no_o_id)) ENGINE=InnoDB;
CREATE TABLE order_line (
  ol_w_id INT, ol_d_id INT, ol_o_id INT, ol_number INT, ol_amount DECIMAL(6,2),
  PRIMARY KEY (ol_w_id, ol_d_id, ol_o_id, ol_number)) ENGINE=InnoDB;
INSERT INTO customer VALUES (1, 1, 7, 'BC', 1000.00, 900.00);
INSERT INTO orders VALUES (1, 1, 1, 7, 5);               -- old order, delivered
INSERT INTO order_line VALUES (1, 1, 1, 1, 900.00);      -- (its 900 is in c_balance)
SELECT * FROM customer;   -- EXPECT: 1 1 7 BC 1000.00 900.00
-- CHECK query, used at the end of each section:
SELECT c.c_credit,
       c.c_balance + COALESCE((SELECT SUM(ol_amount)
          FROM order_line, orders, new_order
          WHERE ol_o_id = o_id AND ol_d_id = 1 AND ol_w_id = 1
            AND o_d_id = 1 AND o_w_id = 1 AND o_c_id = 7
            AND no_o_id = o_id AND no_d_id = 1 AND no_w_id = 1), 0) AS outstanding,
       c.c_credit_lim
FROM customer c WHERE c_w_id = 1 AND c_d_id = 1 AND c_id = 7;
-- EXPECT now: BC | 900.00 | 1000.00

-- ========== SECTION A: ANOMALY UNDER REPEATABLE READ ======================
-- A1 [SESSION A]: Credit Check starts
USE ssi_demo;
SELECT CONNECTION_ID() AS session_A;
SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ;
START TRANSACTION;
SELECT c_balance, c_credit_lim FROM customer
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;          -- EXPECT: 900.00 | 1000.00
SELECT SUM(ol_amount) AS neworder_balance
FROM order_line, orders, new_order
WHERE ol_o_id = o_id AND ol_d_id = 1 AND ol_w_id = 1
  AND o_d_id = 1 AND o_w_id = 1 AND o_c_id = 7
  AND no_o_id = o_id AND no_d_id = 1 AND no_w_id = 1;  -- EXPECT: NULL (= 0)
-- 900 + 0 <= 1000 -> A decides c_credit = 'GC'. PAUSE A. Go to B1.

-- B1 [SESSION B]: New Order for the same customer
USE ssi_demo;
SELECT CONNECTION_ID() AS session_B;
SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ;
START TRANSACTION;
SELECT c_credit FROM customer
WHERE c_w_id = 1 AND c_d_id = 1 AND c_id = 7;          -- EXPECT: BC (shown to customer)
INSERT INTO orders VALUES (1, 1, 2, 7, NULL);
INSERT INTO new_order VALUES (1, 1, 2);
INSERT INTO order_line VALUES (1, 1, 2, 1, 200.00);
COMMIT;
-- EXPECT: everything returns immediately (plain SELECTs under RR are
--         nonlocking snapshot reads). Go back to A2.

-- A2 [SESSION A]:
UPDATE customer SET c_credit = 'GC'
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;          -- EXPECT: 1 row affected, no wait
COMMIT;

-- A3 [ANY SESSION]: run the CHECK query from SECTION 00R.
-- EXPECT: GC | 1100.00 | 1000.00
-- -> B was told 'BC', yet the customer ends with 'GC' while owing 1100 > 1000.
--    NON-SERIALIZABLE (write skew), same as PostgreSQL SSI03 Section A.

-- ===== SECTION B: SERIALIZABLE (LOCKING READS)  [RUN 00R FIRST] ===========
-- A4 [SESSION A]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
SELECT c_balance, c_credit_lim FROM customer
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;          -- EXPECT: 900.00 | 1000.00
SELECT SUM(ol_amount) AS neworder_balance
FROM order_line, orders, new_order
WHERE ol_o_id = o_id AND ol_d_id = 1 AND ol_w_id = 1
  AND o_d_id = 1 AND o_w_id = 1 AND o_c_id = 7
  AND no_o_id = o_id AND no_d_id = 1 AND no_w_id = 1;  -- EXPECT: NULL
-- Both SELECTs ran as SELECT ... FOR SHARE. PAUSE A. Optional: run C1.
-- Go to B2.

-- C1 [SESSION C, optional observer]: shared locks taken by A's reads
SELECT THREAD_ID, OBJECT_NAME, INDEX_NAME, LOCK_TYPE, LOCK_MODE,
       LOCK_STATUS, LOCK_DATA
FROM performance_schema.data_locks
WHERE OBJECT_SCHEMA = 'ssi_demo'
ORDER BY THREAD_ID, OBJECT_NAME, LOCK_TYPE, LOCK_DATA;
-- EXPECT (all A's, all GRANTED): TABLE IS on the four tables, and RECORD:
--   customer   PRIMARY  S,REC_NOT_GAP  '1, 1, 7'
--   orders     PRIMARY  S,REC_NOT_GAP  '1, 1, 1'
--   order_line PRIMARY  S              '1, 1, 1, 1' and 'supremum pseudo-record'
--   new_order  PRIMARY  S              'supremum pseudo-record'
-- The last one is the key: new_order has no row for this customer, so InnoDB
-- locks the whole (empty) range it searched -> nobody can insert into it.

-- B2 [SESSION B]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
SELECT c_credit FROM customer
WHERE c_w_id = 1 AND c_d_id = 1 AND c_id = 7;          -- EXPECT: BC (S lock, compatible)
INSERT INTO orders VALUES (1, 1, 2, 7, NULL);          -- EXPECT: returns immediately
INSERT INTO new_order VALUES (1, 1, 2);
-- EXPECT: THIS INSERT HANGS ("Running..."): its insert-intention lock
--   conflicts with A's S lock on the new_order supremum. Optional: run C2.
-- Go back to A5.

-- C2 [SESSION C, optional observer]: who waits for whom?
SELECT waiting_pid, waiting_query, blocking_pid, blocking_query,
       locked_index, locked_type
FROM sys.innodb_lock_waits;
-- EXPECT: waiting_pid = session_B (INSERT INTO new_order),
--         blocking_pid = session_A, locked_type = RECORD.

-- A5 [SESSION A]:
UPDATE customer SET c_credit = 'GC'
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;
-- A needs X on the customer row, B holds S on it; B waits for A -> cycle.
-- EXPECT (immediately, in ONE of the two sessions):
--   Error Code: 1213. Deadlock found when trying to get lock;
--   try restarting transaction
-- The victim is chosen by InnoDB; in the verification runs it was always B
-- (3 of 3): B's tab shows the 1213 error
-- and A's UPDATE completes; continue with A6.
-- If the victim is A, B's INSERT completes; ROLLBACK in A, then run the rest
-- of B (order_line insert, COMMIT) and retry A from A4.

-- A6 [SESSION A]:
COMMIT;
-- EXPECT: success, c_credit = 'GC' (A serialized BEFORE B).

-- B3 [SESSION B, the victim]: RETRY THE WHOLE NEW ORDER
ROLLBACK;
-- (harmless: InnoDB already rolled B back, including its orders row)
START TRANSACTION;
SELECT c_credit FROM customer
WHERE c_w_id = 1 AND c_d_id = 1 AND c_id = 7;          -- EXPECT: GC (A's result)
INSERT INTO orders VALUES (1, 1, 2, 7, NULL);
INSERT INTO new_order VALUES (1, 1, 2);
INSERT INTO order_line VALUES (1, 1, 2, 1, 200.00);
COMMIT;

-- B4 [ANY SESSION]: CHECK query. EXPECT: GC | 1100.00 | 1000.00
-- = serial order "A then B": B now read 'GC', which A really decided before
--   the $200 order existed. The next Credit Check will set 'BC'.
-- COMPARE with PostgreSQL SSI03 Section B: same protection, but there B
-- never waited and the conflict surfaced as 40001 instead of a lock wait
-- followed by deadlock 1213.
