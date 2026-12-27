-- The Code tab is gone, with everything only it used: the linked folders and their index, the matches,
-- the code insights, their instructions and their jobs. The folders themselves are not touched.
DROP TABLE code_insights;
DROP TABLE code_matches;
DROP TABLE code_match_runs;
DROP TABLE code_chunks_fts;
DROP TABLE code_chunks;
DROP TABLE code_symbols;
DROP TABLE code_files;
DROP TABLE repos;

DELETE FROM templates WHERE kind = 'code_insights';

-- What code insights cost stays in the totals, without the job. Foreign keys are off while migrating, so
-- what would go with a job goes by hand.
UPDATE engine_usage SET job_id = NULL WHERE job_id IN (SELECT id FROM jobs WHERE kind = 'code_insights');
DELETE FROM job_step_runs WHERE job_id IN (SELECT id FROM jobs WHERE kind = 'code_insights');
DELETE FROM jobs WHERE kind = 'code_insights';

UPDATE revision SET value = value + 1;
