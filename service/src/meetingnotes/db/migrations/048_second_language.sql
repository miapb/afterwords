-- The language that a part of the meeting seems to be in, when all of it was written in another one.
-- Null for meetings from before, and when there is no such part.
ALTER TABLE meetings ADD COLUMN second_language TEXT;
