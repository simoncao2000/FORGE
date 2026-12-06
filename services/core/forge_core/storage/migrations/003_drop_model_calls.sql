-- FORGE no longer calls LLM providers; drop the provider call telemetry table.
DROP TABLE IF EXISTS model_calls;
