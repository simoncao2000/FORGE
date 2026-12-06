-- Explicit marker for legacy exercises that cannot run (ADR 004): the scheduler and interview selection
-- filter on quarantine_status instead of guessing from allowlist/kind. Manual legacy exercises that are
-- executable kinds or carry starter code (e.g. transfer diffs) are marked; plain rubric exercises stay.
UPDATE exercise_versions
SET quarantine_status = 'downgraded_legacy'
WHERE origin = 'legacy_pack'
  AND runner = 'manual'
  AND (kind IN ('implementation', 'debugging', 'code_completion') OR TRIM(COALESCE(starter_code, ''), char(9) || char(10) || char(13) || ' ') != '');
