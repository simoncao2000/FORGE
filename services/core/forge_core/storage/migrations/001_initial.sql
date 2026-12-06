CREATE TABLE learners (
    learner_id TEXT NOT NULL PRIMARY KEY,
    locale TEXT NOT NULL,
    explanation_locale TEXT NOT NULL,
    timezone TEXT NOT NULL,
    goals TEXT NOT NULL CHECK (json_valid(goals)),
    preferences TEXT NOT NULL CHECK (json_valid(preferences)),
    created_at TEXT NOT NULL
);

CREATE TABLE skills (
    skill_id TEXT NOT NULL PRIMARY KEY,
    pack_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    track TEXT NOT NULL,
    current_version INTEGER NOT NULL,
    is_practical INTEGER NOT NULL
);

CREATE TABLE skill_versions (
    skill_version_id TEXT NOT NULL PRIMARY KEY,
    skill_id TEXT NOT NULL REFERENCES skills ON DELETE CASCADE,
    version INTEGER NOT NULL,
    objectives TEXT NOT NULL CHECK (json_valid(objectives)),
    prerequisite_ids TEXT NOT NULL CHECK (json_valid(prerequisite_ids)),
    sources TEXT NOT NULL CHECK (json_valid(sources)),
    misconceptions TEXT NOT NULL CHECK (json_valid(misconceptions)),
    content_hash TEXT NOT NULL,
    UNIQUE (skill_id, version)
);

CREATE INDEX skill_versions_skill_id_idx ON skill_versions (skill_id);

CREATE TABLE projects (
    project_id TEXT NOT NULL PRIMARY KEY,
    root_alias TEXT NOT NULL,
    root_path TEXT NOT NULL,
    latest_snapshot_id TEXT REFERENCES snapshots(snapshot_id) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
    created_at TEXT NOT NULL
);

CREATE INDEX projects_latest_snapshot_id_idx ON projects (latest_snapshot_id);

CREATE TABLE snapshots (
    snapshot_id TEXT NOT NULL PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects ON DELETE CASCADE,
    root_alias TEXT NOT NULL,
    commit_sha TEXT,
    dirty_hash TEXT NOT NULL,
    inventory_version INTEGER NOT NULL,
    import_scope TEXT NOT NULL CHECK (json_valid(import_scope)),
    file_count INTEGER NOT NULL,
    excluded_count INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (snapshot_id, project_id)
);

CREATE INDEX snapshots_project_id_idx ON snapshots (project_id);

CREATE TABLE project_skills (
    project_skill_id TEXT NOT NULL PRIMARY KEY,
    snapshot_id TEXT NOT NULL REFERENCES snapshots ON DELETE CASCADE,
    skill_id TEXT NOT NULL REFERENCES skills ON DELETE CASCADE,
    source_spans TEXT NOT NULL CHECK (json_valid(source_spans)),
    relevance REAL NOT NULL,
    hypothesis TEXT NOT NULL,
    approval_status TEXT NOT NULL
);

CREATE INDEX project_skills_snapshot_id_idx ON project_skills (snapshot_id);

CREATE INDEX project_skills_skill_id_idx ON project_skills (skill_id);

CREATE TABLE exercise_versions (
    exercise_version_id TEXT NOT NULL PRIMARY KEY,
    exercise_id TEXT NOT NULL,
    skill_id TEXT NOT NULL REFERENCES skills ON DELETE CASCADE,
    skill_version INTEGER NOT NULL,
    version INTEGER NOT NULL,
    kind TEXT NOT NULL,
    difficulty INTEGER NOT NULL,
    expected_minutes INTEGER NOT NULL,
    runner TEXT NOT NULL,
    verification_kind TEXT NOT NULL,
    simulation_label TEXT,
    prompt TEXT NOT NULL,
    prompt_vi TEXT,
    starter_code TEXT,
    hints TEXT NOT NULL CHECK (json_valid(hints)),
    rubric TEXT NOT NULL CHECK (json_valid(rubric)),
    fixture_hash TEXT NOT NULL,
    test_hash TEXT NOT NULL,
    rubric_hash TEXT NOT NULL,
    solution_ref TEXT,
    quarantine_status TEXT NOT NULL,
    is_diagnostic INTEGER NOT NULL,
    is_transfer INTEGER NOT NULL,
    is_recall INTEGER NOT NULL,
    UNIQUE (exercise_id, version),
    UNIQUE (exercise_version_id, skill_id),
    FOREIGN KEY (skill_id, skill_version) REFERENCES skill_versions(skill_id, version) ON DELETE CASCADE
);

CREATE INDEX exercise_versions_skill_id_idx ON exercise_versions (skill_id);

CREATE TABLE sessions (
    session_id TEXT NOT NULL PRIMARY KEY,
    learner_id TEXT NOT NULL REFERENCES learners ON DELETE CASCADE,
    project_id TEXT REFERENCES projects ON DELETE CASCADE,
    budget_minutes INTEGER NOT NULL,
    stage TEXT NOT NULL,
    state TEXT NOT NULL,
    task_plan TEXT NOT NULL CHECK (json_valid(task_plan)),
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,
    UNIQUE (session_id, learner_id)
);

CREATE INDEX sessions_learner_id_idx ON sessions (learner_id);

CREATE INDEX sessions_project_id_idx ON sessions (project_id);

CREATE TABLE attempts (
    attempt_id TEXT NOT NULL PRIMARY KEY,
    session_id TEXT REFERENCES sessions ON DELETE CASCADE,
    learner_id TEXT NOT NULL REFERENCES learners ON DELETE CASCADE,
    exercise_version_id TEXT NOT NULL REFERENCES exercise_versions ON DELETE CASCADE,
    skill_id TEXT NOT NULL REFERENCES skills ON DELETE CASCADE,
    mode TEXT NOT NULL,
    is_assisted INTEGER NOT NULL,
    highest_hint_level TEXT NOT NULL,
    hint_history TEXT NOT NULL CHECK (json_valid(hint_history)),
    solution_revealed INTEGER NOT NULL,
    state TEXT NOT NULL,
    draft_content TEXT NOT NULL,
    submission_content TEXT,
    submission_hash TEXT,
    self_attestation TEXT NOT NULL,
    docs_policy TEXT NOT NULL,
    assessment_kind TEXT NOT NULL,
    created_at TEXT NOT NULL,
    submitted_at TEXT,
    updated_at TEXT NOT NULL,
    submission_locked INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (session_id, learner_id) REFERENCES sessions(session_id, learner_id) ON DELETE CASCADE,
    FOREIGN KEY (exercise_version_id, skill_id) REFERENCES exercise_versions(exercise_version_id, skill_id) ON DELETE CASCADE
);

CREATE INDEX attempts_session_id_idx ON attempts (session_id);

CREATE INDEX attempts_learner_id_idx ON attempts (learner_id);

CREATE INDEX attempts_exercise_version_id_idx ON attempts (exercise_version_id);

CREATE INDEX attempts_skill_id_idx ON attempts (skill_id);

CREATE TABLE runs (
    run_id TEXT NOT NULL PRIMARY KEY,
    attempt_id TEXT NOT NULL REFERENCES attempts ON DELETE CASCADE,
    runner_identity TEXT NOT NULL,
    image_digest TEXT,
    fixture_version TEXT NOT NULL,
    suite_version TEXT NOT NULL,
    verification_kind TEXT NOT NULL,
    simulation_label TEXT,
    outcome TEXT NOT NULL,
    exit_reason TEXT NOT NULL,
    passed_tests INTEGER NOT NULL,
    total_tests INTEGER NOT NULL,
    stdout_excerpt TEXT NOT NULL,
    stderr_excerpt TEXT NOT NULL,
    elapsed_ms INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX runs_attempt_id_idx ON runs (attempt_id);

CREATE TABLE grades (
    grade_id TEXT NOT NULL PRIMARY KEY,
    attempt_id TEXT NOT NULL REFERENCES attempts ON DELETE CASCADE,
    rubric_version TEXT NOT NULL,
    evidence TEXT NOT NULL CHECK (json_valid(evidence)),
    result TEXT NOT NULL,
    correct INTEGER,
    uncertainty TEXT NOT NULL,
    disagreement_flag INTEGER NOT NULL,
    provisional INTEGER NOT NULL,
    feedback TEXT NOT NULL,
    model_opinion TEXT,
    observed_facts TEXT NOT NULL CHECK (json_valid(observed_facts)),
    supersedes_grade_id TEXT REFERENCES grades(grade_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX grades_attempt_id_idx ON grades (attempt_id);

CREATE INDEX grades_supersedes_grade_id_idx ON grades (supersedes_grade_id);

CREATE TABLE learning_events (
    event_id TEXT NOT NULL UNIQUE,
    learner_id TEXT NOT NULL REFERENCES learners ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL CHECK (json_valid(payload)),
    schema_version INTEGER NOT NULL,
    occurred_at TEXT NOT NULL,
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT NOT NULL UNIQUE
);

CREATE INDEX learning_events_learner_id_idx ON learning_events (learner_id);

CREATE TABLE mastery_views (
    learner_id TEXT NOT NULL REFERENCES learners ON DELETE CASCADE,
    skill_id TEXT NOT NULL REFERENCES skills ON DELETE CASCADE,
    p REAL NOT NULL,
    p_before_last REAL,
    model_version TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    policy_state TEXT NOT NULL,
    evidence_ids TEXT NOT NULL CHECK (json_valid(evidence_ids)),
    independent_pass_count INTEGER NOT NULL,
    distinct_passed_exercises TEXT NOT NULL CHECK (json_valid(distinct_passed_exercises)),
    practical_verified INTEGER NOT NULL,
    first_streak_pass_at TEXT,
    latest_streak_pass_at TEXT,
    last_explanation TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (learner_id, skill_id)
);

CREATE INDEX mastery_views_learner_id_idx ON mastery_views (learner_id);

CREATE INDEX mastery_views_skill_id_idx ON mastery_views (skill_id);

CREATE TABLE reviews (
    review_id TEXT NOT NULL PRIMARY KEY,
    learner_id TEXT NOT NULL REFERENCES learners ON DELETE CASCADE,
    skill_id TEXT NOT NULL REFERENCES skills ON DELETE CASCADE,
    due_local_date TEXT NOT NULL,
    due_utc TEXT NOT NULL,
    timezone TEXT NOT NULL,
    interval_index INTEGER NOT NULL,
    state TEXT NOT NULL,
    last_reviewed_at TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (learner_id, skill_id)
);

CREATE INDEX reviews_learner_id_idx ON reviews (learner_id);

CREATE INDEX reviews_skill_id_idx ON reviews (skill_id);

CREATE TABLE decisions (
    decision_id TEXT NOT NULL PRIMARY KEY,
    learner_id TEXT NOT NULL REFERENCES learners ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects ON DELETE CASCADE,
    snapshot_id TEXT NOT NULL REFERENCES snapshots ON DELETE CASCADE,
    ticket_id TEXT,
    question TEXT NOT NULL,
    chosen_option TEXT NOT NULL,
    alternatives TEXT NOT NULL CHECK (json_valid(alternatives)),
    learner_rationale TEXT NOT NULL,
    verification_links TEXT NOT NULL CHECK (json_valid(verification_links)),
    created_at TEXT NOT NULL,
    FOREIGN KEY (snapshot_id, project_id) REFERENCES snapshots(snapshot_id, project_id) ON DELETE CASCADE
);

CREATE INDEX decisions_learner_id_idx ON decisions (learner_id);

CREATE INDEX decisions_project_id_idx ON decisions (project_id);

CREATE INDEX decisions_snapshot_id_idx ON decisions (snapshot_id);

CREATE TABLE sources (
    source_id TEXT NOT NULL PRIMARY KEY,
    origin TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    title TEXT NOT NULL,
    version_or_commit TEXT NOT NULL,
    span TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    retrieval_status TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    content TEXT NOT NULL,
    learner_id TEXT REFERENCES learners ON DELETE CASCADE,
    project_id TEXT REFERENCES projects ON DELETE CASCADE
);

CREATE INDEX sources_learner_id_idx ON sources (learner_id);

CREATE INDEX sources_project_id_idx ON sources (project_id);

CREATE TABLE model_calls (
    call_id TEXT NOT NULL PRIMARY KEY,
    learner_id TEXT REFERENCES learners ON DELETE CASCADE,
    role TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    status TEXT NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    estimated_cost_usd REAL,
    request_id TEXT,
    error_code TEXT,
    created_at TEXT NOT NULL,
    project_id TEXT REFERENCES projects ON DELETE CASCADE,
    skill_id TEXT REFERENCES skills ON DELETE CASCADE
);

CREATE INDEX model_calls_learner_id_idx ON model_calls (learner_id);

CREATE INDEX model_calls_project_id_idx ON model_calls (project_id);

CREATE INDEX model_calls_skill_id_idx ON model_calls (skill_id);

CREATE TABLE source_chunks (
    chunk_id TEXT NOT NULL PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources ON DELETE CASCADE,
    project_id TEXT REFERENCES projects ON DELETE CASCADE,
    scope TEXT NOT NULL,
    path_or_url TEXT NOT NULL,
    title TEXT NOT NULL,
    text TEXT NOT NULL
);

CREATE INDEX source_chunks_source_id_idx ON source_chunks (source_id);
CREATE INDEX source_chunks_project_id_idx ON source_chunks (project_id);

CREATE VIRTUAL TABLE source_chunks_fts USING fts5(
    chunk_id UNINDEXED, source_id UNINDEXED, project_id UNINDEXED, scope UNINDEXED,
    path_or_url, title, text, tokenize='porter unicode61'
);

CREATE TRIGGER source_chunks_insert AFTER INSERT ON source_chunks BEGIN
    INSERT INTO source_chunks_fts (rowid, chunk_id, source_id, project_id, scope, path_or_url, title, text)
    VALUES (new.rowid, new.chunk_id, new.source_id, new.project_id, new.scope, new.path_or_url, new.title, new.text);
END;

CREATE TRIGGER source_chunks_update AFTER UPDATE ON source_chunks BEGIN
    DELETE FROM source_chunks_fts WHERE rowid = old.rowid;
    INSERT INTO source_chunks_fts (rowid, chunk_id, source_id, project_id, scope, path_or_url, title, text)
    VALUES (new.rowid, new.chunk_id, new.source_id, new.project_id, new.scope, new.path_or_url, new.title, new.text);
END;

CREATE TRIGGER source_chunks_delete AFTER DELETE ON source_chunks BEGIN
    DELETE FROM source_chunks_fts WHERE rowid = old.rowid;
END;
