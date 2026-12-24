-- When each word of a line was said, as core/word_times.py packs it, so that speaker labelling can cut a
-- line where the voice changes. NULL for lines written before this, or when the speech model gives none.
ALTER TABLE segments ADD COLUMN words TEXT;
