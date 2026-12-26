-- Whether someone has lines on the microphone is asked for each person of a meeting, for every meeting in the
-- lists of action items, decisions and standups. Without this, each answer reads all lines of all meetings, and
-- so does each person of a deleted meeting (speaker_id is set to NULL).
CREATE INDEX segments_by_speaker ON segments (speaker_id, track);
