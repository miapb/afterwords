-- Which version of the words in core/summary_words.py a summary's action items were read with. The first one,
-- which every run so far went by, knew English and Norwegian only. A summary read with an older version than
-- the app's is looked through again at the next start, for what that version did not find.
ALTER TABLE action_item_runs ADD COLUMN words INTEGER NOT NULL DEFAULT 1;
