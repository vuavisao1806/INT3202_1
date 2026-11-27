-- ============================================================================
-- SSI01 | WRITE SKEW "ON-CALL DOCTORS" | PostgreSQL 18 (pgAdmin 4 Query Tool)
-- Source: Ports & Grittner (2012), Section 2.1.1, Figure 1.
--
-- IMPORTANT: Do not run this file top-to-bottom. Run the named blocks manually
--            (select the statement(s), then press F5 / "Execute script").
-- Two-session labs require TWO DISTINCT CONNECTIONS (Session A and Session B):
--   pgAdmin: right-click database ssi_demo -> Query Tool, twice.
--   Verify with pg_backend_pid(): the two numbers MUST differ.
-- Optional Session C (third Query Tool) is an observer for pg_locks.
-- Keep the Query Tool "Auto commit" ON: an explicit BEGIN still opens a
-- transaction that stays open until COMMIT / ROLLBACK.
--
-- Business rule: at least ONE doctor must stay on call.
-- Transaction logic: count doctors on call; if count >= 2, take MY doctor off.
-- Sections: 00 -> 00R -> A (REPEATABLE READ) -> 00R -> B (SERIALIZABLE)
--           -> 00R -> C (reader does not block writer).
-- Automated equivalent: write_skew.py configs pg-rr, pg-ser.
-- ============================================================================

-- ====================== SECTION 00: SETUP (ONCE) ===========================
-- Run in a Query Tool connected to database "postgres" (only if ssi_demo
-- does not exist yet), then open all sessions on database ssi_demo.
-- CREATE DATABASE ssi_demo;

-- ============ SECTION 00R: RESET (ONE SESSION; before EVERY section) ========
DROP TABLE IF EXISTS doctors;
CREATE TABLE doctors (
  name    VARCHAR(20) PRIMARY KEY,
  on_call BOOLEAN NOT NULL
);
INSERT INTO doctors VALUES ('Alice', TRUE), ('Bob', TRUE);
SELECT * FROM doctors ORDER BY name;   -- EXPECT: Alice t, Bob t

-- ========== SECTION A: WRITE SKEW UNDER REPEATABLE READ (SI) ===============
-- A1 [SESSION A]:
SELECT pg_backend_pid() AS session_A;
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT COUNT(*) AS A_on_call FROM doctors WHERE on_call;   -- EXPECT: 2
-- PAUSE A. Go to B1 in Session B.

-- B1 [SESSION B]:
SELECT pg_backend_pid() AS session_B;
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT COUNT(*) AS B_on_call FROM doctors WHERE on_call;   -- EXPECT: 2
-- PAUSE B. Go back to A2.

-- A2 [SESSION A]:  (A saw 2 >= 2, so Alice may go off call)
UPDATE doctors SET on_call = FALSE WHERE name = 'Alice';
-- PAUSE A. Go to B2.

-- B2 [SESSION B]:  (B also saw 2 >= 2, so Bob may go off call)
UPDATE doctors SET on_call = FALSE WHERE name = 'Bob';
-- EXPECT: returns immediately (different row, nobody waits).
-- PAUSE B. Go back to A3.

-- A3 [SESSION A]:
COMMIT;
-- Go to B3.

-- B3 [SESSION B]:
COMMIT;
-- EXPECT: COMMIT succeeds.

-- A4 [ANY SESSION]: CHECK
SELECT * FROM doctors ORDER BY name;
SELECT COUNT(*) AS on_call_after FROM doctors WHERE on_call;
-- EXPECT: Alice f, Bob f -> on_call_after = 0. RULE VIOLATED (write skew).
-- WHY: both read the same snapshot (2 doctors), wrote DIFFERENT rows, so SI's
--      first-updater-wins check never fires.

-- ===== SECTION B: SAME SCHEDULE UNDER SERIALIZABLE (SSI)  [RUN 00R FIRST] ====
-- A5 [SESSION A]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT COUNT(*) AS A_on_call FROM doctors WHERE on_call;   -- EXPECT: 2
-- PAUSE A. Go to B4.

-- B4 [SESSION B]:
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT COUNT(*) AS B_on_call FROM doctors WHERE on_call;   -- EXPECT: 2
-- PAUSE B. Optional: go to C1 (observer), then back to A6.

-- C1 [SESSION C, optional observer]: SIRead "locks" held by A and B
SELECT l.pid, l.locktype, l.relation::regclass AS rel, l.page, l.tuple,
       l.mode, l.granted
FROM pg_locks l
WHERE l.mode = 'SIReadLock'
ORDER BY l.pid;
-- EXPECT: one row per session (session_A, session_B):
--         locktype = relation, rel = doctors, mode = SIReadLock, granted = t.
--         (Seq scan of the whole table -> relation-level SIRead lock. An index
--          lookup would show page/tuple level instead.)
-- NOTE: SIReadLock only RECORDS what was read; it never blocks a writer.

-- A6 [SESSION A]:
UPDATE doctors SET on_call = FALSE WHERE name = 'Alice';
-- EXPECT: returns immediately (no blocking).
-- Go to B5.

-- B5 [SESSION B]:
UPDATE doctors SET on_call = FALSE WHERE name = 'Bob';
-- EXPECT: returns immediately (no blocking).
-- Optional: run C2, then back to A7.

-- C2 [SESSION C, optional observer]: is anybody waiting?
SELECT pid, state, wait_event_type, wait_event, LEFT(query, 60) AS last_query
FROM pg_stat_activity
WHERE datname = current_database() AND pid <> pg_backend_pid();
-- EXPECT: A and B: state = 'idle in transaction', wait_event_type = 'Client',
--         wait_event = 'ClientRead' -> both wait for YOU, nobody waits on a lock
--         (a lock wait would show wait_event_type = 'Lock').

-- A7 [SESSION A]:
COMMIT;
-- EXPECT: COMMIT succeeds. Go to B6.

-- B6 [SESSION B]:
COMMIT;
-- EXPECT: ERROR: could not serialize access due to read/write dependencies
--         among transactions   SQLSTATE 40001 (serialization_failure)
-- The transaction is already aborted. IMPORTANT: execute ROLLBACK next
-- (a "no transaction in progress" warning is harmless).
ROLLBACK;
-- Go to B7.

-- B7 [SESSION B]: RETRY THE WHOLE TRANSACTION (PostgreSQL manual, Section 13.5)
BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT COUNT(*) AS B_on_call_retry FROM doctors WHERE on_call;   -- EXPECT: 1
-- 1 < 2 -> application logic does NOT take Bob off call.
COMMIT;

-- A8 [ANY SESSION]: CHECK
SELECT * FROM doctors ORDER BY name;
SELECT COUNT(*) AS on_call_after FROM doctors WHERE on_call;
-- EXPECT: Alice f, Bob t -> on_call_after = 1. RULE PRESERVED.
-- WHY: SSI tracked rw-antidependencies A -> B and B -> A (each read the row
--      the other wrote) and aborted one transaction at commit. Nobody waited.

-- === SECTION C: READER DOES NOT BLOCK WRITER UNDER SSI  [RUN 00R FIRST] =====
-- A9 [SESSION A]: a read-only transaction that stays open
BEGIN ISOLATION LEVEL SERIALIZABLE READ ONLY;
SELECT on_call AS A_alice FROM doctors WHERE name = 'Alice';   -- EXPECT: t
-- HOLD TRANSACTION OPEN. Go to B8.

-- B8 [SESSION B]: update the row A just read
BEGIN ISOLATION LEVEL SERIALIZABLE;
UPDATE doctors SET on_call = FALSE WHERE name = 'Alice';
COMMIT;
-- EXPECT: UPDATE and COMMIT return immediately although A is still open.
-- Go back to A10.

-- A10 [SESSION A]:
SELECT on_call AS A_alice_again FROM doctors WHERE name = 'Alice';
COMMIT;
SELECT on_call AS A_alice_after FROM doctors WHERE name = 'Alice';
-- EXPECT: A_alice_again = t (same snapshot), A_alice_after = f.
-- Equivalent serial order: A -> B. Compare with MySQL SSI01 Section D.
