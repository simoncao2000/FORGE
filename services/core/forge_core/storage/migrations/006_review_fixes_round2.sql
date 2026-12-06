-- Round-2 review fixes for 004. Migrations run at startup, when no run is active.
--
-- 1. Attempts stranded in `evaluating` (runner crashed before the old code recorded a failure) become
--    `evaluation_failed`, which is resubmittable.
UPDATE attempts SET state = 'evaluation_failed' WHERE state = 'evaluating';

-- 2. Pre-004 `import_diff` transfer exercises were created with origin 'legacy_pack' and would be purged as
--    preloaded content. They are learner-generated, so reclassify them as 'agent' (purge never deletes those).
UPDATE exercise_versions SET origin = 'agent' WHERE origin = 'legacy_pack' AND exercise_id LIKE 'ex-transfer-%';
