-- Where the text of an answered call went, in the words the summaries keep. Unlike the address on the job,
-- which moves with a retry, it stays true. NULL on rows written before this.
ALTER TABLE engine_usage ADD COLUMN destination TEXT;
