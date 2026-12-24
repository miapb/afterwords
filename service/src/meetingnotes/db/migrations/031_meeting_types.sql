-- A meeting type is a summary template. NULL on a meeting follows its latest summary, then its series;
-- NULL on a series is the general type.
ALTER TABLE meetings ADD COLUMN type_id INTEGER REFERENCES templates(id) ON DELETE SET NULL;
ALTER TABLE series ADD COLUMN type_id INTEGER REFERENCES templates(id) ON DELETE SET NULL;
