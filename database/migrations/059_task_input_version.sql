-- 059_task_input_version.sql
-- workflow_tasks.input_version: a counter that goes up by one every time a
-- step's input changes, whichever statement changed it (the memory API's
-- replace and merge routes, a retry clearing a flag, a pause hold, data
-- retention trimming). Writers that must replace the whole input send the
-- version they read as expected_version and get a 409 when it moved.
-- Idempotent: safe to re-run.

BEGIN;

ALTER TABLE workflow_tasks
    ADD COLUMN IF NOT EXISTS input_version INTEGER NOT NULL DEFAULT 0;

CREATE OR REPLACE FUNCTION workflow_tasks_bump_input_version()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.input_version := COALESCE(OLD.input_version, 0) + 1;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS workflow_tasks_bump_input_version ON workflow_tasks;
CREATE TRIGGER workflow_tasks_bump_input_version
    BEFORE UPDATE ON workflow_tasks
    FOR EACH ROW
    WHEN (NEW.input IS DISTINCT FROM OLD.input)
    EXECUTE FUNCTION workflow_tasks_bump_input_version();

COMMIT;
