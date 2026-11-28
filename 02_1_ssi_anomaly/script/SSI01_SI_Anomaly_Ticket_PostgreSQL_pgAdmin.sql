-- ============================================================================
-- SSI01 | SI ANOMALY: TWO BUYERS, ONE TICKET LEFT (report section 2.1)
--         | PostgreSQL 18 (pgAdmin 4 Query Tool)
-- Same schedule as the figure "Snapshot isolation" (SI_anomaly.pdf):
--   T1: x <- SELECT COUNT(*) FROM ticket WHERE ticket_name = 'Anh trai say hai'
--   T2: x <- SELECT COUNT(*) ...                      (same query)
--   T1: IF x < 60 THEN INSERT ... ('001', ...); COMMIT
--   T2: IF x < 60 THEN INSERT ... ('002', ...); COMMIT
-- Verified step by step on PostgreSQL 18.7 (tmpfs instance, 2026-11-28),
--   two real connections: Section A -> 61, Section B -> B5 gets 40001, retry -> 60.
-- Connection used by the lab: 127.0.0.1:5433, user postgres, database ssi_demo.
--   Any PostgreSQL 13+ works.
-- Automated equivalent: python si_anomaly.py pg-rr pg-ser (same schedule).
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then F5 / Execute).
-- Two-session labs require TWO DISTINCT CONNECTIONS (Session A = T1, Session B = T2):
--   pgAdmin -> right-click database ssi_demo -> Query Tool, twice (two tabs).
--   Verify with pg_backend_pid(): the two numbers MUST differ.
-- Keep the Query Tool "Auto commit" ON: an explicit BEGIN still opens a
-- transaction that stays open until COMMIT / ROLLBACK.
-- pgAdmin sends a multi-statement selection as ONE request, and its Data
-- Output shows only the LAST statement's result. A block that starts with
-- BEGIN ISOLATION LEVEL ... must have BEGIN as its FIRST statement.
-- If a step goes wrong: run ROLLBACK; in that tab, run 00R, restart the section.
--
-- Scenario: the show 'Anh trai say hai' has 60 seats; 59 are already sold.
--   T1 (user 001) and T2 (user 002) both try to buy the last seat.
--   "IF x < 60 THEN INSERT" is done by hand: read x, and only if x < 60 run
--   the INSERT of the next step.
-- Correct result: exactly 60 tickets; the second buyer must be refused.
-- Why SI fails: T1 and T2 insert DIFFERENT new rows, so they never write the
--   same row and SI sees no conflict. Both decisions were taken on a snapshot
--   that does not contain the other buyer's ticket (write skew / phantom).
-- Sections: 00 -> 00R -> A (REPEATABLE READ = SI: anomaly)
--                -> 00R -> B (SERIALIZABLE = SSI: anomaly prevented) -> 99.
-- ============================================================================

-- ====================== SECTION 00: SETUP (ONCE) ===========================
-- Run this ONE statement alone (pgAdmin's Data Output shows only the result
-- of the LAST statement when several statements are executed together).
SELECT version() AS version,
current_setting('default_transaction_isolation') AS default_isolation;
-- EXPECT: PostgreSQL 1x.x ... | read committed

-- ============ SECTION 00R: RESET (ONE SESSION; before EVERY section) ========
DROP TABLE IF EXISTS ticket;
CREATE TABLE ticket (
    ticket_id   SERIAL PRIMARY KEY,
    user_id     VARCHAR(10)  NOT NULL,
    ticket_name VARCHAR(50)  NOT NULL
);
INSERT INTO ticket (user_id, ticket_name)
SELECT 'old' || i, 'Anh trai say hai' FROM generate_series(1, 59) AS i;   -- 59 sold
-- CHECK query, used at the end of each section:
SELECT COUNT(*) AS sold FROM ticket WHERE ticket_name = 'Anh trai say hai';
-- EXPECT now: 59

-- ===== SECTION A: REPEATABLE READ (= SNAPSHOT ISOLATION)  [RUN 00R FIRST] ==
-- A0 [SESSION A = T1]: run this ONE line ALONE (note the PID)
SELECT pg_backend_pid() AS session_A;
-- A1 [SESSION A = T1]: then run the next block. BEGIN must be the FIRST
--   statement of what you execute: if a query runs before it in the same
--   execution, PostgreSQL rejects it with
--   ERROR: SET TRANSACTION ISOLATION LEVEL must be called before any query (25001)
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT COUNT(*) AS x FROM ticket WHERE ticket_name = 'Anh trai say hai';
-- EXPECT: x = 59  (59 < 60 -> T1 decides to buy)
-- PAUSE A. Go to B0.

-- B0 [SESSION B = T2]: run this ONE line ALONE; the PID MUST differ from A0
SELECT pg_backend_pid() AS session_B;
-- B1 [SESSION B = T2]: then run the next block (BEGIN first, as in A1)
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT COUNT(*) AS x FROM ticket WHERE ticket_name = 'Anh trai say hai';
-- EXPECT: x = 59  (59 < 60 -> T2 also decides to buy)
-- PAUSE B. Go to A2.

-- A2 [SESSION A = T1]:
INSERT INTO ticket (user_id, ticket_name) VALUES ('001', 'Anh trai say hai');
-- EXPECT: INSERT 0 1
COMMIT;                                                   -- EXPECT: success
-- Go to B2.

-- B2 [SESSION B = T2]:
INSERT INTO ticket (user_id, ticket_name) VALUES ('002', 'Anh trai say hai');
-- EXPECT: INSERT 0 1, no wait, no error
COMMIT;                                                   -- EXPECT: success
-- Go to A3.

-- A3 [ANY SESSION]: CHECK
SELECT COUNT(*) AS sold FROM ticket WHERE ticket_name = 'Anh trai say hai';
-- EXPECT: 61   -> 61 tickets for 60 seats: OVERSELL (SI anomaly).
SELECT user_id FROM ticket WHERE user_id IN ('001', '002') ORDER BY user_id;
-- EXPECT: 001 and 002 -> both inserts succeeded ("Insert thành công" x 2).

-- ===== SECTION B: SERIALIZABLE (= SSI)  [RUN 00R FIRST] ====================
-- A4 [SESSION A = T1]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT COUNT(*) AS x FROM ticket WHERE ticket_name = 'Anh trai say hai';
-- EXPECT: x = 59
-- PAUSE A. Go to B4.

-- B4 [SESSION B = T2]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT COUNT(*) AS x FROM ticket WHERE ticket_name = 'Anh trai say hai';
-- EXPECT: x = 59
-- PAUSE B. Go to A5.

-- A5 [SESSION A = T1]:
INSERT INTO ticket (user_id, ticket_name) VALUES ('001', 'Anh trai say hai');
-- EXPECT: INSERT 0 1
COMMIT;                                                   -- EXPECT: success
-- Go to B5.

-- B5 [SESSION B = T2]:
INSERT INTO ticket (user_id, ticket_name) VALUES ('002', 'Anh trai say hai');
-- EXPECT:
--   ERROR:  could not serialize access due to read/write dependencies
--           among transactions
--   DETAIL: Reason code: Canceled on identification as a pivot, during write.
--   SQLSTATE 40001
-- Why: T2 read the set of 'Anh trai say hai' tickets, which T1 changed
--      (T2 -rw-> T1), and T1 read the same set, which T2 is now changing
--      (T1 -rw-> T2). A cycle of rw edges; T1 already committed -> T2 aborts.
-- The error stops the execution, so run ROLLBACK as a SEPARATE step:
ROLLBACK;                                                 -- end the failed transaction

-- B6 [SESSION B = T2]: retry, as an application would
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT COUNT(*) AS x FROM ticket WHERE ticket_name = 'Anh trai say hai';
-- EXPECT: x = 60  (not < 60 -> SOLD OUT, T2 does NOT insert)
COMMIT;

-- B7 [ANY SESSION]: CHECK
SELECT COUNT(*) AS sold FROM ticket WHERE ticket_name = 'Anh trai say hai';
-- EXPECT: 60   -> correct: only T1 got the last seat.

-- ====================== SECTION 99: CLEANUP ================================
DROP TABLE IF EXISTS ticket;
