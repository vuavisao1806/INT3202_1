-- ============================================================================
-- SSI06 | SAME SCHEDULE ON MySQL/InnoDB: NO TABLE-WIDE READ TRACKING
--         | MySQL 8+ (MySQL Workbench)
-- Verified step by step on MySQL 26.10.0 (tmpfs instance).
-- Connection used by the lab: 127.0.0.1:3307, user ssi, database ssi_demo.
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then Ctrl+Shift+Enter, or the lightning
--            icon with the cursor on one statement: Ctrl+Enter).
-- Three connections: Session A, Session B (the two workers) and Session C
--   (observer). Workbench: open the connection 3 times (File -> New Query Tab
--   uses the SAME connection, so open 3 separate connections instead).
--   Verify with CONNECTION_ID(): the numbers MUST differ.
-- Keep auto-commit ON; START TRANSACTION keeps the transaction open.
--
-- Companion of SSI06_SeqScan_SIReadLock_PostgreSQL_pgAdmin.sql. There, the
-- small table (N = 100) is read with a Seq Scan, SSI records a read of the
-- WHOLE table, and two UPDATEs on different keys abort one another.
-- InnoDB always looks the row up through the PRIMARY KEY (the table IS the
-- clustered index) and locks only that index record, for N = 100 and 1000.
-- Sections: 00 -> A -> B -> 00R -> C -> 00R -> D -> 99.
-- ============================================================================

-- ====================== SECTION 00: SETUP (ONCE) ===========================
SELECT VERSION();
USE ssi_demo;
DROP TABLE IF EXISTS ssi06_small, ssi06_big;
CREATE TABLE ssi06_small (k INT PRIMARY KEY, v INT NOT NULL) ENGINE=InnoDB;
CREATE TABLE ssi06_big   (k INT PRIMARY KEY, v INT NOT NULL) ENGINE=InnoDB;
INSERT INTO ssi06_small
  WITH RECURSIVE g(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM g WHERE i < 99)
  SELECT i, 0 FROM g;                                              -- N = 100
INSERT INTO ssi06_big
  WITH RECURSIVE g(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM g WHERE i < 999)
  SELECT i, 0 FROM g;                                              -- N = 1000
ANALYZE TABLE ssi06_small, ssi06_big;

-- ============ SECTION 00R: RESET (ONE SESSION; before C and D) ==============
UPDATE ssi06_small SET v = 0;
UPDATE ssi06_big   SET v = 0;

-- ================ SECTION A: THE PLAN DOES NOT DEPEND ON N =================
-- A1 [ANY SESSION]:
EXPLAIN FORMAT=TRADITIONAL UPDATE ssi06_small SET v = v + 1 WHERE k = 5;
-- EXPECT: type = range, key = PRIMARY, rows = 1
EXPLAIN FORMAT=TRADITIONAL UPDATE ssi06_big SET v = v + 1 WHERE k = 5;
-- EXPECT: type = range, key = PRIMARY, rows = 1   (same plan for both sizes)

-- ================= SECTION B: WHAT DOES THE UPDATE LOCK? ===================
-- B1 [SESSION A]:
SELECT CONNECTION_ID() AS session_A;
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
UPDATE ssi06_small SET v = v + 1 WHERE k = 1;
-- HOLD TRANSACTION OPEN. Go to B2.

-- B2 [SESSION C, observer]:
SELECT object_name, index_name, lock_type, lock_mode, lock_data
FROM performance_schema.data_locks
WHERE object_schema = 'ssi_demo' AND object_name LIKE 'ssi06_%';
-- EXPECT two rows:
--   ssi06_small | NULL    | TABLE  | IX            | NULL
--   ssi06_small | PRIMARY | RECORD | X,REC_NOT_GAP | 1
--   -> only the record k = 1 is locked (IX on the table is an intention
--      lock and does not conflict with other row writers).

-- B3 [SESSION A]:
ROLLBACK;
-- Repeat B1 with ssi06_big and run B2 again: EXPECT the same two rows for
-- ssi06_big. Then ROLLBACK in SESSION A.

-- ===== SECTION C: TWO U ON DIFFERENT KEYS, SMALL TABLE  [RUN 00R FIRST] =====
-- C1 [SESSION A]:
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
UPDATE ssi06_small SET v = v + 1 WHERE k = 1;            -- EXPECT: 1 row affected
-- HOLD TRANSACTION OPEN. Go to C2.

-- C2 [SESSION B]:
SELECT CONNECTION_ID() AS session_B;
SET SESSION TRANSACTION ISOLATION LEVEL SERIALIZABLE;
START TRANSACTION;
UPDATE ssi06_small SET v = v + 1 WHERE k = 2;            -- EXPECT: 1 row affected, no wait
-- C3 [SESSION A]:
COMMIT;                                                   -- EXPECT: success
-- C4 [SESSION B]:
COMMIT;                                                   -- EXPECT: success (no error)
-- C5 [ANY SESSION]: CHECK
SELECT k, v FROM ssi06_small WHERE k IN (1, 2) ORDER BY k;
-- EXPECT: 1 | 1   and   2 | 1   -> both committed at the first attempt.
-- COMPARE with PostgreSQL SSI06 Section C: there B gets 40001.

-- ======== SECTION D: SAME SCHEDULE, BIG TABLE  [RUN 00R FIRST] =============
-- Run C1 .. C5 again with ssi06_big instead of ssi06_small.
-- EXPECT: identical behaviour (no wait, no error, 1 | 1 and 2 | 1).

-- ====================== SECTION 99: CLEANUP ================================
DROP TABLE IF EXISTS ssi06_small, ssi06_big;
