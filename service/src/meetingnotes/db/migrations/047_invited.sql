-- Names from the invitation in the person's calendar, to choose from for the speakers. Not used anywhere until
-- one is chosen, and removed when every speaker has a name, or after a while (see store.py).
CREATE TABLE invited (
  meeting_id INTEGER NOT NULL REFERENCES meetings (id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  added_at TEXT NOT NULL,
  PRIMARY KEY (meeting_id, name)
) WITHOUT ROWID;
