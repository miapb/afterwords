-- The folder with the backups that a job gets the meeting's sound back from before it transcribes the
-- meeting again. NULL for every other job, which finds the sound with the meeting.
ALTER TABLE jobs ADD COLUMN sound_from TEXT;
-- 1 once all of it is there: until then a track can be missing.
ALTER TABLE jobs ADD COLUMN sound_copied INTEGER NOT NULL DEFAULT 0;
