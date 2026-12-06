-- Review fixes for 004: agent-authored exercises created before origin tracking are marked, and legacy
-- executable exercises that cannot run (no inline tests or no file allowlist) become manual so missions stop
-- recommending them and existing attempts can finish.

UPDATE exercise_versions SET origin = 'agent' WHERE exercise_version_id LIKE 'agent-%' AND origin != 'agent';

UPDATE exercise_versions
SET runner = 'manual', entry_command_template = NULL, verification_kind = 'rubric_only'
WHERE origin = 'legacy_pack'
  AND runner != 'manual'
  AND (file_allowlist = '[]' OR (public_tests = '[]' AND protected_tests = '[]'));
