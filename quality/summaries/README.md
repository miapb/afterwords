# Summary quality

For the people who make AfterWords: writes summaries of test meetings through the app's own steps, and counts
what the app then shows against what each meeting is known to hold. It is not part of the app. The numbers are
in [`../RESULTS.md`](../RESULTS.md).

Run it when the instructions for the summary, the model or the code that reads the summary changes, and before a
release. Keep a change only if it finds at least as much and makes up no more. There are about 200 known answers,
so a difference of two or three means nothing.

## Meetings

| Group | Where | What |
| --- | --- | --- |
| Invented | `meetings/` | Eleven: Norwegian (one in Nynorsk), English, one that mixes both, and a short one in German, Swedish, Danish, French and Dutch |
| Long | `meetings/long/` | Two in Norwegian and two in English, three times as long. People change their minds, give a task to somebody else, joke and talk past each other, the speech model got a word wrong here and there, and some deadlines have to be worked out, such as "four weeks before". For models that find nearly everything in the eleven |
| Kept apart | `meetings/apart/` | Three more, for just before a release. Don't look at how they go while you change something: they show whether a change helps in meetings it was not made for |
| AMI | `data/`, fetched | Eight public English meetings of 13 to 37 minutes, with the decisions and tasks people noted down. [AMI Meeting Corpus](https://groups.inf.ed.ac.uk/ami/corpus/), CC BY 4.0. They are played. Deadlines are not counted, and owners neither: the notes only give roles |

Never add a real meeting: this repository is public.

An invented meeting is `<name>.txt`, one line for each time someone speaks, and `<name>.json`:

| Field | Meaning |
| --- | --- |
| `language` | What the summary should be written in. `no\|en`: either |
| `decisions`, `tasks` | What a good summary has |
| `traps` | What sounds like a decision or a task but is not: an idea nobody agreed to, something changed later, a number that was corrected |
| `fine` | True, but nobody should miss it |
| `match`, `not` | Patterns that all have to be in the line, and one that must not be. `<2027-02-15>` is that day however it is written |
| `owner` | Who took it on. More names share it |
| `due` | The days that are right as a deadline. `none`: none is right too |
| `said` | The deadline in words, such as "week 3" |

Write numbers the way the speech model does, "42 000" and not "førtito tusen".

## Run

On GitHub: **Actions > Test summaries > Run workflow**, and choose the branch. It takes a few hours and costs
nothing. The table is on the run's page, and the answers are in its files. A red job did not measure
all its meetings, mostly because Ollama stopped. They are left out of the numbers, and the log says which. To
read only some meetings again, write their names in the field "meetings".

On your own PC, with [Ollama](https://ollama.com) running, in `quality/`:

```
uv sync
uv run python summaries/fetch_ami.py
uv run python summaries/measure.py --name new
uv run python summaries/count.py answers/2026-12-25-qwen3-14b out/new
```

Without `--claude` or `--openai`, `measure.py` only talks to Ollama on the same PC, so nothing is sent anywhere. It uses a fixed seed,
which the app does not, so that two runs of the same code on the same kind of machine give about the same.

`count.py --details` shows every item and what it was taken for. Read the ones that are "not on the list" before
you believe a number: the summary may be right and the pattern too narrow, or AMI's notes not complete.

`count.py <run> --redo <second run>` ticks every action item of the first answer, puts the second in its place as
**Redo summary** does, and counts how many ticks are still there.

### With Claude

This costs money, so Mia decides each time. **Actions > Test summaries with Claude > Run workflow** waits until
Mia approves the run on its page. The key is the secret `CLAUDE_API_KEY` of the environment `claude-test`
(**Settings > Environments**), which has Mia as required reviewer and allows only the branch `dev`. Make a key
for this alone, in a workspace with a spend limit of 2 dollars, and delete it afterwards.

`measure.py --claude` sends the invented, the long and the AMI meetings to the Claude API through the app's own engine, and
stops before 2 dollars. `--stop-at` sets another sum. Before each request it adds the most that the answer can
cost, about 70 cents, so it can stop at 1.30. Unlike the app it sends no request twice, and asks no other model
when Claude refuses. A request that failed counts as 70 cents. The sum is in `out/dollars.json`, and later runs on
the same computer go on from it. On GitHub each run starts from nothing. It is counted from the price list, so the
service's own page has the last word.

### With OpenAI

The same, with **Actions > Test summaries with OpenAI > Run workflow**. One run measures two models: `gpt-6.2-sol`,
which the app suggests at OpenAI, and `gpt-6-luna`, at a twentieth of the price. Both together stop before 2 dollars.
Luna comes first, so that it is measured also when the money runs out.

`measure.py --openai gpt-6-luna` does it for one model. An answer costs at most about 70 cents with Sol and 4 with
Luna, since it may have 64,000 tokens with what the model thinks, as Claude's in the app. So it can stop at 1.30. The
app sets no such limit at OpenAI: an answer that is longer counts here as one that misses everything. A request that
OpenAI refuses costs nothing, and one that failed in another way counts as the most. The sum has a tenth on top of the
price list, which OpenAI takes when a project is bound to a region. The runs with Claude on the same computer count in
the same sum, so do one at a time.

Before the first run, somebody who may change the repository's settings does this once:

1. At OpenAI, an account without credit has to add some first, under **Billing**. The least is 5 dollars, also when
   the run costs less.
2. Make a project there for this alone. In its settings, under **Limits**, set the monthly spend limit to 2 dollars and
   turn on **Enforce a hard limit**. OpenAI can go a little over it.
3. In that project, make a secret key with the permission **All**. OpenAI shows it only once.
4. On GitHub, open **Settings > Environments > New environment** and call it `open-ai-test`. Turn on **Required
   reviewers** and add yourself. Leave **Prevent self-review** off. Choose **Save protection rules**.
5. Under **Deployment branches and tags**, choose **Selected branches and tags** and add `dev`.
6. Under **Environment secrets**, add `OPENAI_API_KEY` with the key. `OPEN_AI_TEST` works too.

The run waits on its page until you choose **Review deployments > Approve and deploy**. Do that in a browser: the
GitHub app for iPhone does not show the button. Afterwards, delete the key at OpenAI and the secret on GitHub.

## What the numbers mean

| Number | Means |
| --- | --- |
| Decisions found, Tasks found | The app shows it in the right list |
| Not in its list, but a word of it in the text | A line somewhere in the summary has its words. Read it to know whether it says so |
| Items not on the list | Made up, or true and not among the known answers. An item with right words and a wrong person is not here but under "Owner wrong" |
| Items in the other list | A decision shown as an action item, or the other way round |
| Owner right, Deadline right in the app | What the person sees. Only for tasks that were found, and deadlines only for tasks that have one |
| In its place in the model's line | The model wrote "task - owner - deadline", as it is asked to. What is missing in the app then, the app lost |
| Elsewhere in the model's line | It stands in the task or first in the line: the model did not follow the form. The app can still learn to read it |
| Wrong in the app, in the model's line | Another person, or another day |
| In the meeting's language | From a few common words |

A small local model makes other mistakes than Claude, which the app recommends. The numbers of one say little about
the other.

The decision log, Compare and Ask are not measured here.

## Where things were said

After a summary the app asks the same model which lines of the transcript show each task and decision, and compares the
person, the day and the amounts with those lines. `where.py` asks about the saved summaries of a run, and counts what
the app then marks:

```
uv run python summaries/where.py answers/2026-12-25-claude-sonnet-5-6 --name new
uv run python summaries/where.py --count new --details
```

Good summaries have few faults, so each is asked about twice: as it is, and with somebody else or another day in
every task that is right. The first shows how often the app marks what is right, the second how many wrong people and
days it catches. It needs Ollama, as above. The second command counts again without a model, for a change in the checks
alone, and shows each item that is marked with its lines.

`measure.py` asks for the lines too, as the app does, so a run with Claude or OpenAI costs about half as much again as
the runs in `../RESULTS.md`.

## Saved answers

`answers/` holds the answers of a run to the invented or the long meetings, with what the app read from them in
`counts.json`. Every pull request counts them again, without a model. When the app reads them in another way,
`test_count.py` says so. Look at the difference, and if it is right:

```
uv run python summaries/count.py answers/<run> --save
```

## Tests

```
uv run pytest
uv run ruff check .
```
