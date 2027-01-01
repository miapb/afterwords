# Working on AfterWords

AfterWords records, transcribes and summarizes meetings on the user's own PC: a Python service (`service/`), a
React interface in a Tauri shell (`ui/`), and a Windows installer and Linux AppImage (`packaging/`). Mia
(`miapb`) maintains it. This repository is public.

`CONTRIBUTING.md` has the checks, the branch names and the commit style. Follow it. This page has what an AI
agent needs besides.

## Never

- Force-close a running AfterWords on someone's PC. That can damage its database. Close it the
  normal way (Quit), and use a scratch `MEETINGNOTES_DATA_DIR` for your own tests.
- Put real meeting text, recordings, names from meetings or keys in code, tests, pictures, issues or pull
  requests. Test data is invented.
- Write about a security hole in an issue, a pull request or a commit before it is fixed in a release. Tell
  Mia, or report it privately as `SECURITY.md` says.
- Skip, disable or loosen a test or a check to get green.
- Run `packaging/test_installer.mjs` on a PC that is in use: it deletes AfterWords and its data.

## Mia decides

Ask before: a merge to `main` or a release, a new feature, a bigger redesign, anything that costs money, and
anything that touches security or privacy. Show pictures of a bigger look change first.

Ask also before anything else that people using the app will notice goes into `dev`, even a small look change or
a feature Mia has agreed to: a yes to build something is not a yes to `dev`. Say in a few plain sentences what
changes for them, with pictures when the look changes.

Package updates and clear fixes of faults go into `dev` without asking, also when people notice them. So do tests
and work that people don't notice. The checks must be green (step 7 below) and a separate review done, and what the
first list names still needs a yes. When you doubt whether a fix is clear, ask.

## Patches

A fix waits for the next version, with everything else in `dev`. From 0.6.0 on, only a fault that can't wait gets a
patch, such as 0.6.1: recordings or meetings that get lost, a crash, a security hole, or something many people run
into. When you find one, tell Mia what happens, who meets it and how often. Mia decides if there is a patch, and
says yes to `main` and to publishing, as for every release. A security hole stays out of public, as under "Never".

A patch is the released version with that fix and nothing else. It is made from `main`, not from `dev`, and comes
back into `dev` the same day. The steps in `packaging/README.md`, under "A patch", replace steps 2, 3 and 7 of "One
job". Step 7 still holds for the pull request that brings it back into `dev`.

## How issues are divided

Every issue has one of GitHub's types: `Feature`, `Bug` or `Task`. Set it on every issue you make, and when an issue
from outside has none. The types replace the labels `feature` and `bug`, so don't add those.

- **Feature:** a parent issue. It is something people would see as one thing, too big for one pull request. It says
  why, what is in it and what is not, without a "Done when" list. Don't build from it: take one of its issues, or
  split it first. Close it with its last issue, and open it again when it gets a new one, with the milestone of that
  issue or none.
- **Bug** or **Task:** one job, with a "Done when" list. A bug is a fault, a task is all other work. It gets a pull
  request of its own, or shares one with other small jobs (see "Small jobs together"). Make it a sub-issue of the
  feature it fits, also a bug. Let it stand alone only when none fits, and don't make a feature for one issue.
  Sub-issues have no sub-issues.
- **Box:** one result in a "Done when" list, never an issue of its own.

A task also gets a label: `enhancement`, `upkeep` (people using the app don't notice it) or `research`. Research
ends with the answer in a comment on the issue, and needs a pull request only when a file changes. Building what it
found is a new issue, or an idea until Mia has agreed.

Write an issue with these headings, in this order:

- **Bug:** `## What happens` (what the person does, what the app shows and what it should do instead; who meets it, how
  often and in which version), `## Done when`.
- **Task:** `## Why` (who needs it, and what is hard or missing today), `## Done when`, and `## Not in it` only when
  somebody could expect more than the issue covers.
- **Feature:** `## Why`, `## In this feature`, `## Not in it`.

Measurements, places in the code and traps go last, under `## For whoever builds it`. What stands above it makes sense
without reading code. A box in "Done when" is a result that can be checked, not a step of the work. Three to five is
normal; with more than seven, see if it is two jobs. Before an issue is closed, every box is ticked, or a comment says
why one is not. Whoever starts an older issue puts it in this shape first. In one from outside, the person's own words
stay, and what is missing goes below them.

Something new that Mia has not agreed to is an idea. Add a line to the issue "Ideas for later" (#749), don't make an
issue for it, and don't build it. After Mia's yes it gets an issue, or opens its old one again, and its line goes.
If you find no yes for something, ask. An idea that somebody from outside sends in keeps its issue, with the label
`idea`, which comes off only after Mia's yes. A milestone is a version and holds only agreed work.

Keep the list short, so that Mia can read it:

- A small, clear fault that you find in the area you work in is mended there, in a commit of its own, and named in the
  pull request and in what the reviewer gets as the issue text. It needs no issue. One that is bigger, needs Mia's yes
  or could change what people have saved gets an issue. In a patch, each other fault waits.
- A security hole is never on the list or in a pull request, however small: see "Never".
- A rare fault that nobody has met joins an open issue about the same part, if there is one.
- What only a real PC can show is a box in #422.
- After each release, the coordinator has the list gone through once: close what is done, move what was not built to the
  next version, and ask Mia about what has stood still for two versions.

To link a sub-issue, use the `id` that `gh api repos/miapb/afterwords/issues/<number> --jq .id` gives, not the
number: `gh api -X POST repos/miapb/afterwords/issues/<parent>/sub_issues -F sub_issue_id=<id>`. To set the type:
`gh api -X PATCH repos/miapb/afterwords/issues/<number> -f type=Bug`.

Mia follows the work on a GitHub Project, "AfterWords", that is filled from the issues and pull requests. So keep
these right, and Mia sees the right thing: the type, the milestone, the labels `idea` and `needs decision`, and the
`Closes #<issue>` line, which shows that a job is being worked on. Keep nothing on the board only, and write no
private notes there: outsiders may see it.

## Small jobs together

Every pull request costs Mia attention and a turn for `dev`, so small jobs in the same area share one. An area is
`ui/`, `service/`, `packaging/`, `e2e/`, the workflows, or the texts.

- **Together,** when none of them needs Mia's yes: tests, guides and other documents, upkeep and tiny clear fixes.
- **On its own,** apart from a small fault mended on the way: a bigger change, anything that needs Mia's yes, a
  database migration, and anything that could lose or change what people have saved. With those last two, nothing else
  is mended. The same goes when you doubt it.
- Give each job its own commit, so that it can be undone alone, and each issue its own `Closes #<issue>` line in
  the description. Add that line before you start the job: it shows that the job is taken. Name the branch
  `<type>/<few-words>`. Describe a chore without an issue in one line in the description.
- Stop at about five jobs, or sooner when the changes no longer read easily in one go.
- When one job holds up the rest, take it out, with its `Closes #` line, and give it its own pull request.
- One session has the pull request. Before you start a small job, look for an open draft with small jobs in the same
  area. If it is someone else's, ask the coordinator who takes the job; without one, ask Mia.
- The review comes after the last job. Once it has started, add no more jobs.

People from outside may go on sending one pull request for each change.

## One job, from start to finish

For small jobs that share a pull request, do steps 1, 4 and 5 for each job, and the others once.

1. **Issue.** Each job has one, with a "Done when" list that can be checked, in the app where people notice the
   change; add the list when it is missing. Search first. If the issue is unclear, ask before you build. A pure
   chore needs no issue, nor does a small fault found on the way.
   Then read the issue's comments and look at the open pull requests, also those from forks. If someone has taken
   the job, don't build a second version: continue a pull request that says `handoff`, review one from outside, or
   leave it. When someone said they would take it but nothing has come, or their pull request has gone quiet, ask
   Mia.
2. **Branch** from a fresh `dev`, named `<type>/<issue>-<few-words>`.
3. **Draft pull request** against `dev` with the first commit, with `Closes #<issue>`. It shows that the job is
   taken. Split a big job, and put small ones together as described above.
4. **Build** what the issue says and nothing else, except a small fault on the way (see "Keep the list short" under
   "How issues are divided"). Write a test that fails without the change, also for each such fault.
5. **Check** with the commands in `CONTRIBUTING.md` for the parts you changed, and add a file in
   `changelog.d/` when people using the app will notice the change.
6. **Review** by the `reviewer` agent, before you mark the pull request ready. Fix each "must fix". After three
   rounds, stop: the issue is unclear, so say what is open and ask.
7. **Ready.** If the change needs Mia's yes for `dev`, ask, and use the label `needs decision` until you have it.
   Then mark the pull request ready and add the label `ready for dev`. Pull requests go into `dev` one at a time.
   The coordinator, the Claude session that hands out the work for Mia, gives the order; without one, ask Mia.
   Merge only when all checks are green (one that CI left out shows as skipped, which is fine) and
   each box in the issue is ticked or explained, with a merge commit.
   One check may still be running then: `Analyze (rust)`, GitHub's security scan of the Rust code, and only when the
   pull request changes nothing in `ui/src-tauri`. If it fails or finds something after the merge, tell Mia, and
   don't write about it in public.

Labels for the queue: `ready for dev` (waits for its turn), `needs decision` (waits for an answer or a step from
Mia; say which in a comment), `handoff` (stopped half-way).

If you stop before the job is done, push the branch, add `handoff`, and comment on the pull request: what is
done, what is left, the next step, and what to look out for. Whoever continues uses that pull request.

## Pull requests from outside

These come from other people, not from Mia or Dependabot. Read the changes before you run them, above all to
workflows, scripts and packages. Review them like our own; the same rules say what may go into `dev`. Give Mia a
draft answer in the chat, not on the pull request: Mia sees it before it is posted, and decides what is closed. If
our own version goes in instead of one that came first, say so in the answer and credit its author with a
`Co-authored-by` line.

## Easy to get wrong

- **API:** after a change, run `uv run meetingnotes openapi --out openapi.json` in `service/`, then
  `npm run api:types` in `ui/`. When `dev` brings conflicts in those files, generate them again.
- **Database:** migrations are numbered files in `service/src/meetingnotes/db/migrations/`. Take the next free
  number again when it is your turn for `dev`, and never change one that has been in a release or a test version.
  A patch has no migration when `dev` already has one that is not released (`packaging/README.md`, "A patch").
- **Guide:** after a change to `GUIDE.md` or `site/index.html`, run `npm run site:guide` in `ui/`.
- **Two systems:** the app runs on Windows and Linux. Paths, sound and the password store differ.
- **Words in the app** are plain and short, and say what the person can do next.
