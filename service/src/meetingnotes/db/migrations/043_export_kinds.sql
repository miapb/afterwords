-- The executive summary of a meeting gets a file of its own beside the full one, so a file is remembered per
-- kind. The table is rebuilt because its key did not have the kind. An earlier file keeps its plain name and
-- counts as the full one: which text it last got was not kept.
CREATE TABLE exports_new (
  id INTEGER PRIMARY KEY,
  meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  target TEXT NOT NULL CHECK (target IN ('file', 'logseq', 'word', 'obsidian')),
  folder TEXT NOT NULL,
  rel_path TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  exported_at TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'full',
  UNIQUE (meeting_id, target, folder, kind)
);
INSERT INTO exports_new (id, meeting_id, target, folder, rel_path, sha256, exported_at)
  SELECT id, meeting_id, target, folder, rel_path, sha256, exported_at FROM exports;
DROP TABLE exports;
ALTER TABLE exports_new RENAME TO exports;
