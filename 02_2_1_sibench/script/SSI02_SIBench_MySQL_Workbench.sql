-- ============================================================================
-- SSI02 | SIBENCH STEP BY STEP | MySQL 8.4+ / InnoDB (MySQL Workbench)
-- Verified step by step on MySQL 26.10.0 (tmpfs instance, 2026-11-27).
-- Connection used by the lab: 127.0.0.1:3307, user ssi, empty password
--   (started with sibench/tmpfs_db.sh start my).
-- Source: Ports & Grittner (2012), Section 8.1.
-- Automated: sibench.py my-ser-ac0 my-ser-ac1
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then Ctrl+Shift+Enter / lightning icon).
-- Two-session labs require TWO DISTINCT CONNECTIONS (Session A and Session B):
--   Workbench Home -> click the same connection tile TWICE (two connection
--   tabs). Verify with CONNECTION_ID(): the two numbers MUST differ.
-- Session C (third connection) is the observer: lock tables + the counters
-- Innodb_row_lock_waits / Innodb_row_lock_time that sibench.py reads.
-- While a statement waits for a lock, that Workbench tab shows "Running...".
--
-- The two SIBench transactions (each request = ONE transaction):
--   Q: SELECT k FROM sibench ORDER BY v, k LIMIT 1      -- full table scan
--   U: UPDATE sibench SET v = v + 1 WHERE k = :k         -- one random key
-- my-ser-ac0: SERIALIZABLE, autocommit=0 -> stmt; COMMIT  (Q = FOR SHARE)
-- my-ser-ac1: SERIALIZABLE, autocommit=1 -> stmt only     (Q = snapshot read)
-- In the benchmark each transaction commits immediately; here we HOLD some
-- of them open so that the overlap of two concurrent workers becomes visible.
-- Sections: 00 -> 00R -> A -> 00R -> B -> 00R -> C.
-- ============================================================================

-- ====================== SECTION 00: SETUP + PLAN CHECK =====================
CREATE DATABASE IF NOT EXISTS ssi_demo;
USE ssi_demo;
SELECT VERSION() AS mysql_version;
DROP TABLE IF EXISTS sibench;
CREATE TABLE sibench (k INT PRIMARY KEY, v INT NOT NULL) ENGINE=InnoDB;
INSERT INTO sibench VALUES (0,0),(1,0),(2,0),(3,0),(4,0),(5,0),(6,0),(7,0),(8,0),(9,0);
ANALYZE TABLE sibench;
EXPLAIN FORMAT=TRADITIONAL SELECT k FROM sibench ORDER BY v, k LIMIT 1;
-- EXPECT: type = ALL, Extra = Using filesort -> Q really scans the table.
-- (Plain EXPLAIN on MySQL 26.10 prints a TREE instead:
--  "Limit -> Sort: sibench.v, sibench.k -> Table scan on sibench".)

-- ============ SECTION 00R: RESET (ONE SESSION; before EVERY section) ========
USE ssi_demo;
UPDATE sibench SET v = 0;
SELECT k, v FROM sibench ORDER BY k;   -- EXPECT: 10 rows, v = 0

-- C0 [SESSION C, observer]: counters BEFORE a section (write the numbers down)
SHOW GLOBAL STATUS LIKE 'Innodb_row_lock_waits';
SHOW GLOBAL STATUS LIKE 'Innodb_row_lock_time';    -- milliseconds

-- ======== SECTION A: DOES AN UNCOMMITTED U BLOCK A Q?  (writer vs reader) ====
-- A1 [SESSION A]: worker 1 is in the middle of U on key 3
USE ssi_demo;
SELECT CONNECTION_ID() AS session_A;
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 0;
UPDATE sibench SET v = v + 1 WHERE k = 3;
-- HOLD TRANSACTION OPEN (no COMMIT yet). Go to B1.

-- B1 [SESSION B]: worker 2 runs Q as configured in my-ser-ac0
USE ssi_demo;
SELECT CONNECTION_ID() AS session_B;
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 0;
SELECT k FROM sibench ORDER BY v, k LIMIT 1;
-- EXPECT: HANGS. The scan needs an S lock on key 3, A holds X on it.
-- Optional: run C1. Go back to A2.

-- C1 [SESSION C, observer]: who waits for whom?
SELECT waiting_pid, waiting_query, blocking_pid, blocking_query,
       wait_age, locked_index, locked_type
FROM sys.innodb_lock_waits;
-- EXPECT: waiting_pid = session_B, blocking_pid = session_A.

-- A2 [SESSION A]:
COMMIT;
-- EXPECT: B1 completes right after this COMMIT and returns k = 0.

-- B2 [SESSION B]: end Q's transaction (the benchmark does this immediately)
COMMIT;

-- A3 [SESSION A]: same situation again, now for my-ser-ac1
UPDATE sibench SET v = v + 1 WHERE k = 3;
-- (autocommit is still 0 in Session A -> transaction stays OPEN)
-- Go to B3.

-- B3 [SESSION B]: worker 2 runs Q as configured in my-ser-ac1
SET autocommit = 1;
SELECT k FROM sibench ORDER BY v, k LIMIT 1;
-- EXPECT: returns IMMEDIATELY with k = 0 (nonlocking consistent read of the
--         last committed versions; key 3 is read from the undo log).
-- Go back to A4.

-- A4 [SESSION A]:
COMMIT;
-- C2 [SESSION C]: re-run C0 -> Innodb_row_lock_waits grew by 1 (only B1).
-- RESULT: under my-ser-ac0 a writer blocks Q; under my-ser-ac1 it does not.
-- Compare with PostgreSQL SSI02 Section A: Q never waits there.

-- === SECTION B: DOES AN OPEN Q BLOCK A U?  (reader vs writer) [RUN 00R] =====
-- A5 [SESSION A]: worker 1 is in the middle of Q (my-ser-ac0, not committed)
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 0;
SELECT k FROM sibench ORDER BY v, k LIMIT 1;   -- EXPECT: 0
-- HOLD TRANSACTION OPEN. Optional: run C3. Go to B4.

-- C3 [SESSION C, observer]: locks taken by a plain SELECT
SELECT THREAD_ID, INDEX_NAME, LOCK_TYPE, LOCK_MODE, LOCK_STATUS, LOCK_DATA
FROM performance_schema.data_locks
WHERE OBJECT_SCHEMA = 'ssi_demo' AND OBJECT_NAME = 'sibench'
ORDER BY THREAD_ID, LOCK_TYPE, LOCK_DATA;
-- EXPECT: TABLE lock IS + RECORD locks mode S (next-key) on PRIMARY for
--         ALL 10 keys and 'supremum pseudo-record' -> the whole table.

-- B4 [SESSION B]: worker 2 runs U on any key
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 1;
UPDATE sibench SET v = v + 1 WHERE k = 7;
-- EXPECT: HANGS until A commits: it needs X on key 7, A holds S on it.
-- Go back to A6.

-- A6 [SESSION A]:
COMMIT;
-- EXPECT: B4 completes right after this COMMIT.
-- C4 [SESSION C]: re-run C0 -> Innodb_row_lock_waits grew by 1.
-- RESULT: under my-ser-ac0 every Q blocks every U for the duration of the scan.
--   In sibench.py this shows up as higher p95 of U and more lock waits as the
--   table (= scan time) and the number of workers grow.
-- Under my-ser-ac1 Q's transaction ENDS when the SELECT ends and takes no row
-- locks, so this situation cannot occur.

-- == SECTION C: TWO U ON THE SAME KEY (ww-conflict)  [RUN 00R FIRST] ========
-- A7 [SESSION A]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 0;
UPDATE sibench SET v = v + 1 WHERE k = 5;
-- HOLD TRANSACTION OPEN. Go to B5.

-- B5 [SESSION B]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
SET autocommit = 0;
UPDATE sibench SET v = v + 1 WHERE k = 5;
-- EXPECT: HANGS (waits for A's X lock). Go back to A8.

-- A8 [SESSION A]:
COMMIT;
-- EXPECT: B5 completes WITHOUT error (it re-reads the current row: v = 1 -> 2).

-- B6 [SESSION B]:
COMMIT;
SELECT v FROM sibench WHERE k = 5;   -- EXPECT: 2
-- RESULT: InnoDB resolves a ww-conflict by WAITING, not by aborting.
-- Compare with PostgreSQL SSI02 Section C: there B gets 40001 and must retry.
-- So for MySQL, sibench.py retries come only from deadlock (1213) or
-- lock wait timeout (1205), while lock waits are counted by InnoDB.
