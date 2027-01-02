-- Where in its meeting each task and decision of a summary was said, as the summary engine pointed it out after it
-- had written the summary. match_key, owner and due_text are what the app read then, so that what a person changes
-- since is not doubted. doubts_json is a list of {"kind", "what"}: see core/said.py.
CREATE TABLE said_notes (
  id INTEGER PRIMARY KEY,
  meeting_id INTEGER NOT NULL REFERENCES meetings (id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('task', 'decision')),
  match_key TEXT NOT NULL,
  owner TEXT,
  due_text TEXT,
  doubts_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX said_notes_by_meeting ON said_notes (meeting_id);
-- A line goes with its transcript, so that a new one is never pointed into by an old number.
CREATE TABLE said_lines (
  note_id INTEGER NOT NULL REFERENCES said_notes (id) ON DELETE CASCADE,
  segment_id INTEGER NOT NULL REFERENCES segments (id) ON DELETE CASCADE,
  PRIMARY KEY (note_id, segment_id)
) WITHOUT ROWID;
CREATE INDEX said_lines_by_segment ON said_lines (segment_id);
