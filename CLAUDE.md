# Knock

A job search app for one person, the owner. It finds companies that are hiring, lists the jobs that fit, drafts short
emails in the owner's voice, and sends the ones the owner approves. The number that matters is **replies per month**.

The owner is the person named in `owner/owner.toml`. While that file says `FILL_IN`, this copy belongs to nobody yet:
follow `docs/setup/adapt-to-a-new-person.md` before anything else.

**Setup must do this:** `SEC_USER_AGENT` in `outreach/sources/formd.py` (line 73) still holds the previous owner's contact email. Replace it with the new owner's contact before the first SEC lookup or job run (step 1.2 of that guide), then delete this line.

"He", "his" and "him" in code comments mean the owner. `#` and a number, `refresh/` or a dated plan in a comment points
to the repo this copy was made from, which you do not have. `#9` was its record of decisions; here that is
`docs/decisions.md`.

## Start here

1. Read `docs/decisions.md`. Every number and rule comes from there, and it wins over every other doc. When the owner
   changes a decision, write it there first, with the date.
2. `docs/how-it-works.md` says how the parts fit. `docs/README.md` lists every doc.
3. Before a large change, write a short plan and get the owner's yes.

## What runs

`~/Knock` is the live checkout: the one folder that may use the real database and the real Gmail sign-in
(`live_checkout.py`). Everywhere else, use the scratch settings below.

| Job | Runs | In this copy |
|---|---|---|
| `com.knock.outreach-api` | `python -m outreach.api`: the app on port 3100 | on |
| `com.knock.outreach-crawl` | `python -m outreach.crawl tick`, every 5 minutes: reads job boards | on |
| `com.knock.outreach-sources` | `python -m outreach.sources run-due`, daily 06:30: finds companies and boards | on |
| `com.knock.outreach-needs-you` | every 30 minutes: collects questions for the owner | on |
| `com.knock.outreach-sender` | `python -m outreach.sending run`, every 2 minutes: sends approved emails | off |
| every other job | `outreach/deploy/jobs.py`, with one line on what each does | off |

`OFF` in `outreach/deploy/jobs.py` decides which jobs the installer sees. Keep this table in step with it.

Data stays outside this repo: the store in `~/Library/Application Support/outreach/`, Gmail sign-ins in
`~/Library/Application Support/outreach-mail/`, logs in `~/Library/Logs/outreach/`. Never print a Gmail secret.

## What agents never do

- Claude never approves or sends an email. Approval is the owner's click, sending is the sender's job.
- Claude never runs the new sender in any checkout; launchd does.
- Never call a write route of the API (`outreach/api`: port 3100, or `OUTREACH_API_PORT` in a workspace) by any means, on
  any port: approve, approve all, unapprove, skip, save, pause, resume, release, send, priority, settle, and every other
  POST, PUT or DELETE under `/api/`. `.claude/settings.json` denies curl, wget, httpie, python, node, bun and deno
  commands that name one, and `.claude/hooks/block_api_writes.py` refuses a command that names a loopback host together
  with such a path or a write. Both read only the command text, so the rule still covers every other way. Keep both
  files as they are.
- A workspace never binds 3100.
- Never write a draft from facts that are not in `mail/me.md` or given by the owner. Never guess an email address.
- Never ask the owner to paste a password, key or token in the chat.
- Never delete the store.

**Only in the live checkout:** `python -m outreach.sending run` (with or without `--dry-run`: a dry run still reads
Gmail), `python -m outreach.sending auth` (writes the real sign-in), `python -m outreach.sending whoami` (reads it),
every `python -m outreach.crawl` command, `python -m outreach.sources` commands that fetch or seed, every command that
calls a model (`first_drafter`, `followup_drafter`, `judge`, `reader`), and `python -m outreach.deploy install`
and `rollback`. The owner runs `auth` in their own Terminal.

## Emails

- While a `FILL_IN` is left in the owner's files, `outreach/owner.py` refuses every draft and blocks every stored one.
  Never work around it. `owner/README.md` lists the files.
- An approved email goes only to the address the owner approved it for (`message.approved_to`). Every write that approves
  must set it, and every write that takes an approval back clears it.
- An email in doubt (`send_unknown`) is never sent again. The owner says in the Outbox whether it went out. Never answer
  that for them.
- Send next and Send now are the owner's clicks in the Outbox. Send next puts an approved email first in its account's
  queue. Send now goes on the sender's next tick, also outside sending hours. For both, every stop still applies: no-go,
  bounce, reply hold, paused or closed company, the account's pause and sign-in. For Send now, at most 3 can go past the
  account's day limit, and one that could not go on the New York day the owner clicked it becomes Send next.
- Drafting goes through the Knock tools (`outreach/mcp`) and `.claude/skills/cold-email/SKILL.md`. `draft_brief` builds
  the input in code, and `save_draft` refuses a draft without its `brief_id`. A change that lets a draft skip the brief
  breaks this rule.
- The Knock tools may not write `linkedin_log` or `outreach_touch`, with one exception: `log_sent`, after the owner says
  a LinkedIn request went out.

## Working in a workspace

| Setting | Points at | Default |
|---|---|---|
| `OUTREACH_DB` | the store. Opening the default outside `~/Knock` is refused | the real store |
| `OUTREACH_GMAIL_DIR` | Gmail client and sign-in | the real folder |
| `OUTREACH_MAIL_HOME` | the folder with `me.md` | `mail/` |
| `OUTREACH_SOURCES_DIR` | downloaded source files | `sources/` next to the store |
| `OUTREACH_OWNER`, `OUTREACH_VOICE_DIR` | the owner file and the voice folder | `owner/` |

- Python is `/opt/homebrew/bin/python3` (3.14). Set up once with `uv venv --python /opt/homebrew/bin/python3 && uv sync`.
- Tests: `uv run python -m unittest discover -s tests -t .`, and `pnpm test` in `web/`. `tests/__init__.py` points every
  test at scratch settings and a made-up owner. No test may send, crawl or read a real path.
- Write the test first and watch it fail for the right reason. Every bug fix starts with a test that shows the bug.
- Read `docs/design/README.md` before changing a page.
- One branch and one pull request per piece of work, always into the main branch.

## Putting a change live

In `~/Knock`: `git pull --ff-only`, then `uv sync`, then `uv run python -m outreach.install` (applies a new migration),
then `(cd web && pnpm install --frozen-lockfile && pnpm build)`, then
`launchctl kickstart -k gui/$(id -u)/com.knock.outreach-api`. Then run the tests.

- Before merging a change in `outreach/rules`, run `uv run python -m outreach.rules.rebuild --check`. It says whether every
  job has to be decided again, which can take half an hour with a full store.
- A new or changed job: `uv run python -m outreach.deploy plan`, read it, then `uv run python -m outreach.deploy install`.
- To undo a change, use `git revert`, never a reset.

## Writing

Plain words, short sentences, no em dashes or en dashes in anything a person reads.
