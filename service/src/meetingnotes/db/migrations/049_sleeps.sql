-- When the PC slept during a recording, which is left out of the sound: at_ms is the place in the recording,
-- after_ms how long after the meeting's start it fell asleep, so that a new start time moves it too.
CREATE TABLE sleeps (
  meeting_id INTEGER NOT NULL REFERENCES meetings (id) ON DELETE CASCADE,
  after_ms INTEGER NOT NULL,
  slept_ms INTEGER NOT NULL,
  at_ms INTEGER NOT NULL,
  PRIMARY KEY (meeting_id, after_ms)
) WITHOUT ROWID;
CREATE TRIGGER sleeps_insert_rev AFTER INSERT ON sleeps BEGIN UPDATE revision SET value = value + 1; END;
