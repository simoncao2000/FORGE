-- Agent-authored curriculum: DB is the single source of truth for skills, prerequisites, exercises, and objectives.

ALTER TABLE skills ADD COLUMN origin TEXT NOT NULL DEFAULT 'legacy_pack';
ALTER TABLE skills ADD COLUMN author TEXT;
ALTER TABLE skills ADD COLUMN difficulty INTEGER NOT NULL DEFAULT 2;
ALTER TABLE skills ADD COLUMN created_at TEXT NOT NULL DEFAULT '';
ALTER TABLE skills ADD COLUMN updated_at TEXT NOT NULL DEFAULT '';

CREATE TABLE skill_prerequisites (
    skill_id TEXT NOT NULL REFERENCES skills(skill_id) ON DELETE CASCADE,
    prerequisite_id TEXT NOT NULL REFERENCES skills(skill_id) ON DELETE CASCADE,
    author TEXT,
    created_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (skill_id, prerequisite_id),
    CHECK (skill_id != prerequisite_id)
);

CREATE INDEX skill_prerequisites_prereq_idx ON skill_prerequisites (prerequisite_id);

-- Backfill normalized prerequisite edges from existing skill_versions rows.
INSERT OR IGNORE INTO skill_prerequisites (skill_id, prerequisite_id)
SELECT s.skill_id, je.value
FROM skills s
JOIN skill_versions sv ON sv.skill_id = s.skill_id AND sv.version = s.current_version
JOIN json_each(sv.prerequisite_ids) je
WHERE typeof(je.value) = 'text'
  AND je.value != s.skill_id
  AND EXISTS (SELECT 1 FROM skills p WHERE p.skill_id = je.value);

ALTER TABLE exercise_versions ADD COLUMN origin TEXT NOT NULL DEFAULT 'legacy_pack';
ALTER TABLE exercise_versions ADD COLUMN author TEXT;
ALTER TABLE exercise_versions ADD COLUMN file_allowlist TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(file_allowlist));
ALTER TABLE exercise_versions ADD COLUMN entry_command_template TEXT;
ALTER TABLE exercise_versions ADD COLUMN limits TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(limits));
ALTER TABLE exercise_versions ADD COLUMN starter_files TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(starter_files));
ALTER TABLE exercise_versions ADD COLUMN public_tests TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(public_tests));
ALTER TABLE exercise_versions ADD COLUMN protected_tests TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(protected_tests));
ALTER TABLE exercise_versions ADD COLUMN reference_solution TEXT CHECK (reference_solution IS NULL OR json_valid(reference_solution));
ALTER TABLE exercise_versions ADD COLUMN created_at TEXT NOT NULL DEFAULT '';

ALTER TABLE learners ADD COLUMN learning_objectives TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(learning_objectives));
ALTER TABLE sessions ADD COLUMN learning_objectives TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(learning_objectives));

ALTER TABLE runs ADD COLUMN test_author TEXT;
