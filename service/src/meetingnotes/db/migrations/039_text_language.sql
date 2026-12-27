-- 1 when the instructions that the latest summary was written with name another language than the meeting's, 0 when
-- not, NULL while nobody looked: the next start does (store.backfill_other_language), since that takes Python code.
ALTER TABLE meetings ADD COLUMN other_language INTEGER CHECK (other_language IN (0, 1));
-- The language of the title, the summary and what is taken from it; NULL when it is not known.
ALTER TABLE meetings ADD COLUMN text_language TEXT
  GENERATED ALWAYS AS (CASE WHEN other_language = 1 THEN NULL ELSE language END) VIRTUAL;
