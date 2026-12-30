-- What is left to do so that the text of deleted meetings is gone from the files too (see tidy.py).
CREATE TABLE tidy (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  -- Meetings deleted since the search tables were last cleaned. Not 0 to begin with, so that they are once.
  deletes INTEGER NOT NULL DEFAULT 1,
  -- 1 until the file has been written anew once.
  rewrite INTEGER NOT NULL DEFAULT 1,
  rewrite_tried_at TEXT
);
INSERT INTO tidy (id) VALUES (1);

CREATE TRIGGER meetings_delete_tidy AFTER DELETE ON meetings
BEGIN UPDATE tidy SET deletes = deletes + 1 WHERE id = 1; END;
