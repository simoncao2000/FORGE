-- Keep every file of a multi-file submission so retries of submitted/evaluation_failed attempts run the full set.
ALTER TABLE attempts ADD COLUMN submission_files TEXT CHECK (submission_files IS NULL OR json_valid(submission_files));
