-- The folder with the backups that a job gets the meeting's sound back from before it transcribes the
-- meeting again. NULL once that is done, and for every other job, which finds the sound with the meeting.
ALTER TABLE jobs ADD COLUMN sound_from TEXT;
