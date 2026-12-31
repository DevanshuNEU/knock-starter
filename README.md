# Knock

Knock is a job search app that runs on one Mac, for one person. It finds companies that are hiring, lists the jobs that fit, and helps write short emails to people at those companies.

It never sends an email by itself. Each email waits in the Outbox until the person clicks Approve.

**This is a clean copy.** It holds no jobs, contacts, emails or sign-ins. One line still holds the previous owner's contact email, and setup must replace it (step 1.2 of the [agents' guide](docs/setup/adapt-to-a-new-person.md)). Every other place that needs the new owner's details says `FILL_IN`. While one is left, Knock writes no drafts, and sending is off. The job rules are still set for a junior software engineer in the US until someone changes them.

To put it on a Mac, start with [Set up Knock on a new Mac](docs/setup/new-mac.md).

## What it does

1. **Finds companies.** Every morning it reads public lists of employers and job boards.
2. **Reads their job boards.** Every five minutes it checks the boards that are due and saves new jobs.
3. **Decides which jobs fit.** It looks at the title, the years asked, the location and the visa wording. Code does this, not AI.
4. **Shows them on the Jobs page.** The person opens a job, passes on it, or marks it applied.
5. **Drafts emails, if switched on.** Claude writes a first email and one follow-up from a fact file. Checks run on every draft.
6. **Sends what was approved.** Emails go out slowly from the person's own account, on weekdays, up to a daily limit.
7. **Asks when unsure.** Open questions go to the Needs you page.

## How the parts connect

```mermaid
flowchart LR
  lists[Public company lists] --> sources[sources]
  sources --> store[(Store: one SQLite file)]
  boards[Job boards] --> crawl[crawl]
  crawl --> rules[rules] --> store
  store --> app[App: api and web]
  app -- Approve --> store
  store --> draft[drafters] --> store
  store --> sender[sending] --> mail[Gmail or Mail.app]
```

Knock is one program with one database. The background jobs are separate runs of the same code. macOS starts them on a schedule through launchd, its built-in scheduler.

## Where things live

| Folder or file | What is in it |
|---|---|
| `outreach/` | All the Python code of the running app |
| `outreach/rules/` | Which titles, levels, places and visa wording fit. The word lists are in `config.toml` |
| `outreach/sources/` | Finding companies and their job boards |
| `outreach/crawl/` | Reading job boards |
| `outreach/pipeline/`, `outreach/ranking/` | The job list and the order of companies |
| `outreach/review/` | The Needs you questions |
| `outreach/drafting/`, `outreach/drafts/` | What a draft is built from, and the checks on every draft |
| `outreach/first_drafter/`, `outreach/followup_drafter/` | The nightly jobs that write drafts |
| `outreach/sending/` | Email accounts, daily limits and sending |
| `outreach/api/` | The local server behind the app |
| `outreach/mcp/` | The tools Claude Code uses to read Knock and save drafts |
| `outreach/store/` | The database and its migrations |
| `outreach/deploy/`, `launchd/` | Installing and stopping the background jobs |
| `web/` | The pages you see in the browser |
| `owner/` | Everything about the owner: name, link, voice, phrases never to use |
| `mail/me.md` | The fact file. Drafts may only use facts from here |
| `tests/` | Python tests |
| `docs/` | Setup guides, decisions, how it works and design rules |
| `CLAUDE.md`, `.claude/` | Rules and safety blocks for the agents that work on this repo |

The person's database is not in this repo. It lives in `~/Library/Application Support/outreach/`, and Gmail sign-ins live in `~/Library/Application Support/outreach-mail/`. Logs are in `~/Library/Logs/outreach/`.

## Run it

**On a new Mac, for real use:** follow [Set up Knock on a new Mac](docs/setup/new-mac.md).

**In a workspace, to change the code:** this uses a scratch store, so real data is safe. You need Python 3.14, uv, Node 20.19 and pnpm 10.28.1. The setup guide shows how to install them.

```sh
uv venv --python /opt/homebrew/bin/python3 && uv sync
(cd web && pnpm install --frozen-lockfile && pnpm build)
mkdir -p .context/scratch
export OUTREACH_DB="$PWD/.context/scratch/outreach.db" OUTREACH_API_PORT=3190
uv run python -m outreach.install
uv run python -m outreach.api
```

Then open http://127.0.0.1:3190. The lists are empty on a new store. Press Control and C to stop it.

**Tests:** `uv run python -m unittest discover -s tests -t .` from the repo root, and `pnpm test` in `web/`.

The live app uses port 3100. Its commands refuse to run from any folder except the one named in `live_checkout.py`.

## Read next

| You want to | Read |
|---|---|
| Put Knock on a Mac | [docs/setup/new-mac.md](docs/setup/new-mac.md) |
| Fit this copy to its owner (for agents) | [docs/setup/adapt-to-a-new-person.md](docs/setup/adapt-to-a-new-person.md) |
| Start the agents on that Mac | [docs/setup/first-prompt.md](docs/setup/first-prompt.md) |
| Know the working rules and what runs | [CLAUDE.md](CLAUDE.md) |
| See the rules in force and the owner's choices | [docs/decisions.md](docs/decisions.md) |
| Understand how a job and an email move through Knock | [docs/how-it-works.md](docs/how-it-works.md) |

Code comments often say "he" or "his". That means the owner, whoever that is. A `#` with a number in a comment points to an issue in the repo this copy was made from, which is not shared.
