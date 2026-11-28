-- ============================================================================
-- SSI03 | TPC-C++ CREDIT CHECK vs NEW ORDER | PostgreSQL 18 (pgAdmin 4)
-- Verified step by step on PostgreSQL 18.7 (tmpfs instance).
-- Connection used by the lab: 127.0.0.1:5433, user postgres, database ssi_demo
--   (started with sibench/tmpfs_db.sh start pg). Any PostgreSQL 13+ works.
-- Sources: Cahill (2009) PhD thesis, Section 5.3.2 Figure 5.1 (Credit Check)
--          and Section 5.3.3 (the simplest cycle: Credit Check <-> New Order);
--          Ports & Grittner (2012), Section 8.2 (DBT-2++).
-- Automated equivalent (full benchmark): dbt2pp.py run pg-si pg-ssi pg-ssi-noro
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then F5 / Execute).
-- Two-session labs require TWO DISTINCT CONNECTIONS (Session A and Session B):
--   pgAdmin -> open Query Tool twice on the same database (two tabs).
--   Verify with pg_backend_pid(): the two numbers MUST differ.
-- Optional Session C (third Query Tool) is an observer for pg_locks.
-- Keep the Query Tool "Auto commit" ON: an explicit BEGIN still opens a
-- transaction that stays open until COMMIT / ROLLBACK.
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
-- Non-serializable outcome (SI): B READ 'BC' AND final c_credit = 'GC' while
--   the outstanding total is 1100 > 1000 -> matches neither serial order.
-- Sections: 00 -> 00R -> A (REPEATABLE READ = SI) -> 00R -> B (SERIALIZABLE)
--           -> 00R -> C (SERIALIZABLE, other commit order).
-- ============================================================================

-- ====================== SECTION 00: SETUP (ONCE) ===========================
SELECT version();
SHOW default_transaction_isolation;   -- EXPECT: read committed

-- ============ SECTION 00R: RESET (ONE SESSION; before EVERY section) ========
DROP TABLE IF EXISTS order_line, new_order, orders, customer;
CREATE TABLE customer (
  c_w_id INT, c_d_id INT, c_id INT,
  c_credit CHAR(2), c_credit_lim DECIMAL(12,2), c_balance DECIMAL(12,2),
  PRIMARY KEY (c_w_id, c_d_id, c_id));
CREATE TABLE orders (
  o_w_id INT, o_d_id INT, o_id INT, o_c_id INT, o_carrier_id INT,
  PRIMARY KEY (o_w_id, o_d_id, o_id));
CREATE INDEX idx_orders_customer ON orders (o_w_id, o_d_id, o_c_id, o_id);
CREATE TABLE new_order (
  no_w_id INT, no_d_id INT, no_o_id INT,
  PRIMARY KEY (no_w_id, no_d_id, no_o_id));
CREATE TABLE order_line (
  ol_w_id INT, ol_d_id INT, ol_o_id INT, ol_number INT, ol_amount DECIMAL(6,2),
  PRIMARY KEY (ol_w_id, ol_d_id, ol_o_id, ol_number));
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

-- ========== SECTION A: ANOMALY UNDER REPEATABLE READ (= SI) ===============
-- A1 [SESSION A]: Credit Check starts
SELECT pg_backend_pid() AS session_A;
-- ^ Run the line above ALONE first (note the PID), then run from BEGIN on:
--   BEGIN ... ISOLATION LEVEL must be the FIRST statement of an execution,
--   otherwise ERROR 25001 "must be called before any query".
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT c_balance, c_credit_lim FROM customer
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;          -- EXPECT: 900.00 | 1000.00
SELECT SUM(ol_amount) AS neworder_balance
FROM order_line, orders, new_order
WHERE ol_o_id = o_id AND ol_d_id = 1 AND ol_w_id = 1
  AND o_d_id = 1 AND o_w_id = 1 AND o_c_id = 7
  AND no_o_id = o_id AND no_d_id = 1 AND no_w_id = 1;  -- EXPECT: NULL (= 0)
-- 900 + 0 <= 1000 -> A decides c_credit = 'GC'. PAUSE A. Go to B1.

-- B1 [SESSION B]: New Order for the same customer
SELECT pg_backend_pid() AS session_B;
-- ^ Run the line above ALONE first (note the PID), then run from BEGIN on:
--   BEGIN ... ISOLATION LEVEL must be the FIRST statement of an execution,
--   otherwise ERROR 25001 "must be called before any query".
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT c_credit FROM customer
WHERE c_w_id = 1 AND c_d_id = 1 AND c_id = 7;          -- EXPECT: BC (shown to customer)
INSERT INTO orders VALUES (1, 1, 2, 7, NULL);
INSERT INTO new_order VALUES (1, 1, 2);
INSERT INTO order_line VALUES (1, 1, 2, 1, 200.00);
COMMIT;
-- EXPECT: COMMIT succeeds immediately. Go back to A2.

-- A2 [SESSION A]:
UPDATE customer SET c_credit = 'GC'
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;          -- EXPECT: UPDATE 1, no wait
COMMIT;                                                 -- EXPECT: success

-- A3 [ANY SESSION]: run the CHECK query from SECTION 00R.
-- EXPECT: GC | 1100.00 | 1000.00
-- -> B was told 'BC', yet the customer ends with 'GC' while owing 1100 > 1000.
--    Neither serial order produces this: NON-SERIALIZABLE (write skew,
--    Cahill 2009 Section 5.3.3).

-- ======== SECTION B: SERIALIZABLE (SSI)  [RUN 00R FIRST] ===================
-- A4 [SESSION A]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT c_balance, c_credit_lim FROM customer
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;          -- EXPECT: 900.00 | 1000.00
SELECT SUM(ol_amount) AS neworder_balance
FROM order_line, orders, new_order
WHERE ol_o_id = o_id AND ol_d_id = 1 AND ol_w_id = 1
  AND o_d_id = 1 AND o_w_id = 1 AND o_c_id = 7
  AND no_o_id = o_id AND no_d_id = 1 AND no_w_id = 1;  -- EXPECT: NULL
-- PAUSE A. Optional: run C1. Go to B2.

-- C1 [SESSION C, optional observer]: SSI read locks held by A
SELECT pid, locktype, relation::regclass AS rel, page, tuple, mode
FROM pg_locks WHERE mode = 'SIReadLock' ORDER BY pid, rel;
-- EXPECT: only rows of session_A, all mode SIReadLock: tuple locks on
--   customer / orders / order_line, page locks on their indexes, and a
--   relation lock on new_order_pkey (the empty range A searched for
--   undelivered orders = the "predicate" that B's INSERT will hit).
--   They are NOT conflicting locks: nobody will wait on them.

-- B2 [SESSION B]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT c_credit FROM customer
WHERE c_w_id = 1 AND c_d_id = 1 AND c_id = 7;          -- EXPECT: BC
INSERT INTO orders VALUES (1, 1, 2, 7, NULL);
INSERT INTO new_order VALUES (1, 1, 2);
INSERT INTO order_line VALUES (1, 1, 2, 1, 200.00);
-- EXPECT: all three INSERTs return immediately (A's SIReadLocks do not block).
COMMIT;
-- EXPECT: COMMIT succeeds. Go back to A5.

-- A5 [SESSION A]:
UPDATE customer SET c_credit = 'GC'
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;
-- EXPECT (immediately, on this UPDATE):
--   ERROR: could not serialize access due to read/write dependencies
--          among transactions
--   SQLSTATE 40001
-- Why: A read new_order (B then inserted into it: A -rw-> B) and B read
-- c_credit (A now writes it: B -rw-> A). Cycle, and B already committed.
ROLLBACK;

-- A6 [SESSION A]: RETRY THE WHOLE CREDIT CHECK (new snapshot)
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT c_balance, c_credit_lim FROM customer
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;          -- EXPECT: 900.00 | 1000.00
SELECT SUM(ol_amount) AS neworder_balance
FROM order_line, orders, new_order
WHERE ol_o_id = o_id AND ol_d_id = 1 AND ol_w_id = 1
  AND o_d_id = 1 AND o_w_id = 1 AND o_c_id = 7
  AND no_o_id = o_id AND no_d_id = 1 AND no_w_id = 1;  -- EXPECT: 200.00
-- 900 + 200 = 1100 > 1000 -> c_credit = 'BC'
UPDATE customer SET c_credit = 'BC'
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;
COMMIT;

-- A7 [ANY SESSION]: CHECK query. EXPECT: BC | 1100.00 | 1000.00
-- = serial order "B then A". Nobody waited; A paid with one retry.

-- ==== SECTION C: SERIALIZABLE, A COMMITS FIRST  [RUN 00R FIRST] ============
-- Same reads, but now the Credit Check finishes before New Order commits.
-- A8 [SESSION A]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT c_balance, c_credit_lim FROM customer
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;          -- EXPECT: 900.00 | 1000.00
SELECT SUM(ol_amount) AS neworder_balance
FROM order_line, orders, new_order
WHERE ol_o_id = o_id AND ol_d_id = 1 AND ol_w_id = 1
  AND o_d_id = 1 AND o_w_id = 1 AND o_c_id = 7
  AND no_o_id = o_id AND no_d_id = 1 AND no_w_id = 1;  -- EXPECT: NULL
-- Go to B3.

-- B3 [SESSION B]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT c_credit FROM customer
WHERE c_w_id = 1 AND c_d_id = 1 AND c_id = 7;          -- EXPECT: BC
INSERT INTO orders VALUES (1, 1, 2, 7, NULL);
INSERT INTO new_order VALUES (1, 1, 2);
INSERT INTO order_line VALUES (1, 1, 2, 1, 200.00);
-- Do NOT commit yet. Go back to A9.

-- A9 [SESSION A]:
UPDATE customer SET c_credit = 'GC'
WHERE c_id = 7 AND c_d_id = 1 AND c_w_id = 1;          -- EXPECT: UPDATE 1, no wait
COMMIT;                                                 -- EXPECT: success
-- Go to B4.

-- B4 [SESSION B]:
COMMIT;
-- EXPECT: ERROR: could not serialize access due to read/write dependencies
--         among transactions (SQLSTATE 40001). B has already been rolled back.
-- The application retries New Order: it now reads c_credit = 'GC'
-- (= serial order "A then B").
ROLLBACK;

-- B5 [ANY SESSION]: CHECK query. EXPECT: GC | 900.00 | 1000.00
-- (B's order is gone until the retry; a retried New Order would see 'GC').
-- LESSON: SSI aborts whichever transaction commits LAST in the dangerous
--   structure; nobody is ever blocked by a reader. Compare with
--   SSI03 MySQL Workbench Section B, where the same schedule DEADLOCKS.
