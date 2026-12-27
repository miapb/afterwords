-- 1 while the title is one that the app took from a summary: a new summary may give the meeting another one. 0 when
-- a person wrote it, and for every title from before, as nobody knows who wrote those.
ALTER TABLE meetings ADD COLUMN title_from_app INTEGER NOT NULL DEFAULT 0;
