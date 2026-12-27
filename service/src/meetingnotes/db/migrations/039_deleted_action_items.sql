-- The action items that a person deleted and whose line is still in the summary. Without them, a deleted item would
-- come back when any other line of the summary is edited. position is its place among the summary's items, and
-- read_from its line, as in action_items. A summary that is made again starts without them.
CREATE TABLE deleted_action_items (
  id INTEGER PRIMARY KEY,
  meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  read_from TEXT NOT NULL
);
CREATE INDEX deleted_action_items_by_meeting ON deleted_action_items(meeting_id);
