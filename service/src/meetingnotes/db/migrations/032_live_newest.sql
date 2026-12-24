-- What was said after the last line of a running recording: written again every couple of seconds, so it
-- can still change. Only for the screen. It is never in segments, so no search, summary or export has it.
CREATE TABLE live_newest (
  meeting_id INTEGER NOT NULL REFERENCES live_transcripts(meeting_id) ON DELETE CASCADE,
  track TEXT NOT NULL CHECK (track IN ('mic', 'system')),
  start_ms INTEGER NOT NULL,
  end_ms INTEGER NOT NULL,
  text TEXT NOT NULL
);

CREATE INDEX live_newest_by_meeting ON live_newest (meeting_id, start_ms);

-- 0 while this PC is too slow for the newest words.
ALTER TABLE live_transcripts ADD COLUMN keeps_up INTEGER NOT NULL DEFAULT 1;

-- Whatever ends the recording, also the recovery after a crash.
CREATE TRIGGER live_newest_end AFTER UPDATE OF status ON meetings
WHEN OLD.status = 'recording' AND NEW.status <> 'recording'
BEGIN DELETE FROM live_newest WHERE meeting_id = NEW.id; END;
