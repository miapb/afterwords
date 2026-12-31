-- The model that AfterWords runs itself is one more engine.
DROP TRIGGER meetings_engine_insert;
DROP TRIGGER meetings_engine_update;
CREATE TRIGGER meetings_engine_insert BEFORE INSERT ON meetings
WHEN NEW.engine NOT IN ('ollama', 'claude_api', 'openai', 'local')
BEGIN SELECT RAISE(ABORT, 'unknown summary engine'); END;
CREATE TRIGGER meetings_engine_update BEFORE UPDATE OF engine ON meetings
WHEN NEW.engine NOT IN ('ollama', 'claude_api', 'openai', 'local')
BEGIN SELECT RAISE(ABORT, 'unknown summary engine'); END;
