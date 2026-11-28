-- ============================================================================
-- SSI05 | TICKET SALE: TWO BUYERS, ONE TICKET LEFT | MySQL 8.4+ / InnoDB (Workbench)
-- Verified step by step on MySQL 26.10.0 (tmpfs instance, 2026-11-27).
-- Connection used by the lab: 127.0.0.1:3307, user ssi, empty password
--   (started with sibench/tmpfs_db.sh start my).
-- Automated equivalent (full benchmark): ticket.py run my-ser
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then Ctrl+Shift+Enter / lightning icon).
-- Two-session labs require TWO DISTINCT CONNECTIONS (Session A and Session B):
--   Workbench Home -> click the same connection tile TWICE (two connection
--   tabs). Verify with CONNECTION_ID(): the two numbers MUST differ.
-- While a statement waits for a lock, that Workbench tab shows "Running...".
--
-- Scenario: a concert sells ONE ticket class 'VIP' with quota = 60;
--   59 tickets are already sold. Buyers A and B both try to buy the last one.
-- Two ways to write "buy one ticket":
--   COUNT-INSERT : count the sold tickets; if count < quota, insert a ticket.
--   COUNTER      : UPDATE inventory SET remaining = remaining - 1
--                  WHERE remaining > 0; if 1 row changed, insert a ticket.
-- Correct result: exactly 60 tickets, the other buyer gets "SOLD OUT".
-- (Under PostgreSQL REPEATABLE READ = SI, COUNT-INSERT sells 61: see the
--  PostgreSQL SSI05 file. This file covers MySQL SERIALIZABLE only.)
-- Sections: 00 -> 00R -> A (A buys first) -> 00R -> B (both count first)
--           -> 00R -> C (COUNTER).
-- ============================================================================

-- ====================== SECTION 00: SETUP (ONCE) ===========================
CREATE DATABASE IF NOT EXISTS ssi_demo;
USE ssi_demo;
SELECT VERSION() AS mysql_version;
SHOW VARIABLES LIKE 'innodb_deadlock_detect';       -- EXPECT: ON

-- ============ SECTION 00R: RESET (ONE SESSION; before EVERY section) ========
USE ssi_demo;
DROP TABLE IF EXISTS ticket_sale, inventory, ticket_type;
CREATE TABLE ticket_type (type INT PRIMARY KEY, name VARCHAR(20), quota INT NOT NULL,
                          price DECIMAL(10,2) NOT NULL) ENGINE=InnoDB;
CREATE TABLE inventory (type INT PRIMARY KEY, remaining INT NOT NULL) ENGINE=InnoDB;
CREATE TABLE ticket_sale (request_id INT PRIMARY KEY, type INT NOT NULL,
                          buyer VARCHAR(20), INDEX ix_sale_type (type)) ENGINE=InnoDB;
INSERT INTO ticket_type VALUES (1, 'VIP', 60, 500.00);
INSERT INTO inventory VALUES (1, 1);                      -- 60 - 59 = 1 left
INSERT INTO ticket_sale
  WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 59)
  SELECT i, 1, 'earlier' FROM n;
-- CHECK query, used at the end of each section:
SELECT (SELECT COUNT(*) FROM ticket_sale WHERE type = 1) AS sold,
       (SELECT quota FROM ticket_type WHERE type = 1)     AS quota,
       (SELECT remaining FROM inventory WHERE type = 1)   AS remaining;
-- EXPECT now: 59 | 60 | 1

-- ===== SECTION A: COUNT-INSERT, A FINISHES ITS INSERT BEFORE B COUNTS ======
-- A1 [SESSION A]:
USE ssi_demo;
SELECT CONNECTION_ID() AS session_A;
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;          -- EXPECT: 59 (< 60)
INSERT INTO ticket_sale VALUES (100, 1, 'A');             -- EXPECT: 1 row affected
-- PAUSE A (not committed yet). Go to B1.

-- B1 [SESSION B]:
USE ssi_demo;
SELECT CONNECTION_ID() AS session_B;
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;
-- EXPECT: THIS SELECT HANGS ("Running..."): under SERIALIZABLE it is a
--   locking read (S) and must lock A's new, uncommitted row 100.
-- Go back to A2.

-- A2 [SESSION A]:
COMMIT;
-- EXPECT: as soon as A commits, B's COUNT (B1) returns 60.

-- B2 [SESSION B]: 60 >= 60 -> B shows "SOLD OUT" and inserts nothing
COMMIT;

-- B3 [ANY SESSION]: CHECK query. EXPECT: 60 | 60 | 1
-- (inventory is not used in this section). B only WAITED, nothing aborted.

-- ===== SECTION B: COUNT-INSERT, BOTH COUNT BEFORE EITHER INSERTS  [00R] ====
-- A3 [SESSION A]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;          -- EXPECT: 59
-- PAUSE A. Go to B4.

-- B4 [SESSION B]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;
-- EXPECT: 59 at once. A and B both hold SHARED next-key locks on the whole
--   type = 1 range of ix_sale_type (S locks are compatible). Go to A4.

-- A4 [SESSION A]:
INSERT INTO ticket_sale VALUES (100, 1, 'A');
-- EXPECT: THIS INSERT HANGS: its insert-intention lock conflicts with B's
--   S lock on the range. Go to B5.

-- B5 [SESSION B]:
INSERT INTO ticket_sale VALUES (101, 1, 'B');
-- EXPECT (immediately, in ONE of the two sessions):
--   Error Code: 1213. Deadlock found when trying to get lock;
--   try restarting transaction
-- B waits for A and A waits for B. In the verification runs the victim was
-- B; A's INSERT then completes. (If the victim is A: swap the roles below.)

-- A5 [SESSION A]:
COMMIT;                                                   -- EXPECT: success

-- B6 [SESSION B]: the victim retries the whole purchase
ROLLBACK;
START TRANSACTION;
SELECT COUNT(*) FROM ticket_sale WHERE type = 1;          -- EXPECT: 60 -> SOLD OUT
COMMIT;

-- B7 [ANY SESSION]: CHECK query. EXPECT: 60 | 60 | 1
-- Correct, but MySQL both WAITED (A4) and ABORTED (B5): same outcome as
-- PostgreSQL SSI, which aborts without waiting.

-- ===== SECTION C: COUNTER  [RUN 00R FIRST] ================================
-- A6 [SESSION A]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
SELECT price FROM ticket_type WHERE type = 1;             -- EXPECT: 500.00 (preparation)
UPDATE inventory SET remaining = remaining - 1
WHERE type = 1 AND remaining > 0;                         -- EXPECT: 1 row affected
INSERT INTO ticket_sale VALUES (100, 1, 'A');
-- PAUSE A. Go to B8.

-- B8 [SESSION B]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
SELECT price FROM ticket_type WHERE type = 1;             -- EXPECT: 500.00, no wait
UPDATE inventory SET remaining = remaining - 1
WHERE type = 1 AND remaining > 0;
-- EXPECT: THIS UPDATE HANGS (A holds X on the inventory row). Go to A7.

-- A7 [SESSION A]:
COMMIT;
-- EXPECT: as soon as A commits, B's UPDATE (B8) returns "0 row(s) affected":
--   it re-read the LATEST row (remaining = 0) -> B shows "SOLD OUT".

-- B9 [SESSION B]:
COMMIT;

-- B10 [ANY SESSION]: CHECK query. EXPECT: 60 | 60 | 0
-- Pure waiting: no deadlock, no error, B did NOT redo its preparation.
-- COMPARE with PostgreSQL SSI05 Section D: there B also waits, but then gets
-- 40001 and must redo the whole transaction.
