-- Agent-first sessions: last external agent client and its handoff note.
ALTER TABLE sessions ADD COLUMN agent_client TEXT;
ALTER TABLE sessions ADD COLUMN context_summary TEXT NOT NULL DEFAULT '';

-- Every grade names its evidence source. Backfill existing rows:
-- runner-backed decisions inherit the latest run's verification kind,
-- explicit manual regrades were made by the local learner, and the rest
-- (assessor output, pending placeholders) are model judgment.
ALTER TABLE grades ADD COLUMN evidence_source TEXT NOT NULL DEFAULT 'model_judgment';

UPDATE grades
SET evidence_source = (
    SELECT runs.verification_kind
    FROM runs
    WHERE runs.attempt_id = grades.attempt_id
    ORDER BY runs.created_at DESC, runs.run_id DESC
    LIMIT 1
)
WHERE result IN ('pass', 'fail', 'infra_error')
  AND EXISTS (SELECT 1 FROM runs WHERE runs.attempt_id = grades.attempt_id);

UPDATE grades
SET evidence_source = 'learner_self_attestation'
WHERE result IN ('pass', 'fail')
  AND observed_facts LIKE '%regrade_reason=%';
