# Contributing to AfterWords

Thanks for taking the time. AfterWords is a small project with one maintainer, so replies can take a
few days.

## Ways to help

- **Report a bug or ask for a feature** with the forms under Issues. Never paste meeting text,
  recordings, transcripts or API keys into an issue: describe the steps instead.
- **Report a security problem** privately, as `SECURITY.md` describes, not in an issue.
- **Pick something to do.** An issue of the type Feature gathers smaller issues: pick one of those, and
  send one pull request for it. `idea` is not agreed yet, so ask there before you build it. `help wanted` often needs a
  computer that the maintainer does not have.
- **Send a pull request.** For anything larger than a small fix, open an issue first, so we can agree
  on the approach before you spend time on it.

**Before you start,** check that nobody else is on it: look for an open pull request that names the issue,
or a comment from someone who is taking it. If it is free, comment that you are taking it. If a pull request
is labelled `handoff` or has been quiet for long, ask there whether you can continue it.

If your change only makes something faster or tidier, open an issue first and say what it improves, with a
measurement for speed. Some parts will be replaced soon, and we don't want your work to be lost.

## Set up

You need Windows 10 or 11, or Linux, with [uv](https://docs.astral.sh/uv/) and Node 24. The desktop
shell also needs Rust (stable): on Windows the MSVC toolchain with Visual Studio's C++ tools, on Linux
the packages that `ui/README.md` lists. The parts and how to run them:

| Part | Folder | Guide |
| --- | --- | --- |
| Local service (Python) | `service/` | `service/README.md` |
| Interface and desktop shell (React, Tauri) | `ui/` | `ui/README.md` |
| Windows installer and Linux AppImage | `packaging/` | `packaging/README.md` |
| Tests that use the whole app | `e2e/` | `e2e/README.md` |
| Test app for phones, not released | `phone/` | `phone/README.md`, also for its checks |

`npm run dev:mock` in `ui/` runs the interface with sample data and no service, which is enough for
most interface changes.

## Checks

Run what CI runs for the part you changed, before you mark the pull request ready for review. CI leaves out the
checks of parts that your files can't change (`packaging/changed-parts.mjs`), and runs them all after the merge.

```
# ui/
npm ci
npm run typecheck
npm run lint
npx vitest run

# ui/src-tauri/
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked

# service/
uv sync --frozen --extra audio --extra openvino --extra claude-api --extra secrets
uv run --frozen ruff check src tests
uv run --frozen pytest -q -n 4 --dist loadgroup
uv run --frozen pytest -q ../quality/summaries

# e2e/, for any change of ui/ or service/, after "npm run build" in ui/
npm ci
npm run typecheck
npm test
```

Add or change tests with the code. If you change the service's API, update `service/openapi.json`
and run `npm run api:types` in `ui/`. If you change the headings in `core/summary_words.py`, update
`service/section-names.json`; the test that fails says how.

AI agents read `CLAUDE.md` first, and `.claude/agents/` holds the instructions for the reviewer and the tester.
Both build on this file.

## Pull requests

- Branch from `dev` and open the pull request against `dev`. `main` holds released versions.
- Name the branch `<type>/<short-name>`: the type is the Conventional Commits type of the change,
  and the short name is a few lowercase words joined by hyphens, for example `fix/flaky-decisions-test`
  or `feat/meeting-tags`. Add the issue number when there is one: `fix/16-auto-update`. Leave it out when
  several issues share the branch.
  Types: `feat`, `fix`, `docs`, `test`, `refactor`, `perf`, `build`, `ci`, `chore`.
  Branches made by tools keep their own names (`dependabot/...`, `claude/...`).
- The branch is deleted when its pull request is merged, so start each change from a fresh `dev`.
- Keep one change per pull request, and say what it changes for the person using the app. A few tiny fixes,
  tests or texts in the same part may share one: give each its own commit, and each issue its own "Closes #" line.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/), for example
  `fix(export): keep line breaks in notes`.
- New dependencies need a reason in the pull request, and a licence that the installer may ship
  (`THIRD_PARTY.md`; the build stops on GPL).
- Test data must be invented. Never commit real meetings, recordings or keys; CI scans every push for
  secrets with gitleaks.
- Note a user-facing change in a file of its own in `changelog.d/`, not in `CHANGELOG.md`.
  [changelog.d/README.md](changelog.d/README.md) says how.

By sending a pull request you agree that your contribution is licensed under the Apache License 2.0,
like the rest of the project (`LICENSE`).

Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).
