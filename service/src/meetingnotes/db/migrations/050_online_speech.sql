-- A service can turn speech into text. What it got is counted beside the engines' answers: audio_ms is how
-- much sound that was, NULL for text.
CREATE TABLE engine_usage_new (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,
  meeting_id INTEGER REFERENCES meetings(id) ON DELETE SET NULL,
  job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
  run TEXT NOT NULL,
  purpose TEXT NOT NULL CHECK (purpose IN ('summary', 'compare', 'ask', 'code_insights', 'transcription')),
  engine TEXT NOT NULL,
  engine_display_name TEXT,
  model TEXT NOT NULL,
  input_tokens INTEGER,
  output_tokens INTEGER,
  cost_usd REAL,
  cost_basis TEXT NOT NULL CHECK (cost_basis IN ('list', 'reported', 'local', 'unknown')),
  destination TEXT,
  audio_ms INTEGER
);
INSERT INTO engine_usage_new (id, created_at, meeting_id, job_id, run, purpose, engine, engine_display_name,
                              model, input_tokens, output_tokens, cost_usd, cost_basis, destination)
  SELECT id, created_at, meeting_id, job_id, run, purpose, engine, engine_display_name,
         model, input_tokens, output_tokens, cost_usd, cost_basis, destination FROM engine_usage;
DROP TABLE engine_usage;
ALTER TABLE engine_usage_new RENAME TO engine_usage;
CREATE INDEX engine_usage_by_time ON engine_usage (created_at);
CREATE INDEX engine_usage_by_meeting ON engine_usage (meeting_id);
CREATE INDEX engine_usage_by_job ON engine_usage (job_id);
CREATE TRIGGER engine_usage_insert_rev AFTER INSERT ON engine_usage BEGIN UPDATE revision SET value = value + 1; END;
-- The person chose to transcribe this meeting on the PC, after a service failed.
ALTER TABLE jobs ADD COLUMN on_this_pc INTEGER NOT NULL DEFAULT 0;
