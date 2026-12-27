-- The language a person chose for a job that transcribes a meeting again. NULL for every other job, also
-- the first transcription, which finds the language itself.
ALTER TABLE jobs ADD COLUMN language TEXT;
