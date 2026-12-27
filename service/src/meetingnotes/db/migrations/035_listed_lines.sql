-- The lines of the summary whose every word is in the action items list, as JSON [[start, end], ...], decided when
-- the items are taken. The interface leaves these out of the summary. Working them out from the summary later
-- could name a line whose task never came into the list. Empty until the items are taken again.
ALTER TABLE action_item_runs ADD COLUMN listed_lines TEXT;

-- The line that an item was read from, with the label over its group in front, and a line break between them. For the
-- row of a table the table's head is there too. A line that is there again in the next version of the summary is the
-- same task, however it is read then. Empty for items made by hand, and until the items are taken again.
ALTER TABLE action_items ADD COLUMN read_from TEXT;
