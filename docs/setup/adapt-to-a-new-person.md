# Fit this copy of Knock to its owner

For the agents working in this copy. Follow it from the top. The Mac steps are in [new-mac.md](new-mac.md). In this guide "they" is the new owner, the person this copy is for.

The copy arrives empty: no names, accounts, facts or data, except one contact email that step 1.2 replaces. Each other place that needs the owner's details says `FILL_IN`. The job rules are still set for a junior software engineer in the US, so Part 2 changes them.

There are three parts. Finish each part's check before the next one starts.

| Part | Result | When |
|---|---|---|
| [1. Who this copy is for](#part-1-who-this-copy-is-for) | The owner's choices are written down, and you have seen that nothing can be drafted or sent | First, always |
| [2. The job board](#part-2-the-job-board) | The Jobs page shows jobs this person wants | Before any board is loaded |
| [3. Emails](#part-3-emails) | Drafts in their words, sent from their account after they approve | Only when they ask |

## Rules that hold in every part

- Sending and drafting stay off until Part 3. The owner approves every email in the app. You never approve, send or run `python -m outreach.sending run`.
- Keep `.claude/settings.json` and `.claude/hooks/block_api_writes.py` as they are. They stop agents from approving or sending.
- Use only facts the person gave you. Ask when something is missing. Leave a `FILL_IN` in place rather than guess.
- Leave the word `'owner'` alone where code uses it as a stored value, such as `actor="owner"`, `by="owner"` or SQL. The database checks it. Leave the `com.knock.*` job names too.
- Commands that use the real store run only in `~/Knock`. In a Conductor workspace, set `OUTREACH_DB` to a file under `.context/` first.
- A number like `#123` in a comment or doc is an issue in the repo this copy was made from. The new owner can't open that repo, so don't look the number up or link it. The rules still in force are in `docs/decisions.md`; `#9` means that file.
- Line numbers below are from the first commit of this copy. If one has moved, search for the quoted text.
- Before the first edit, run the whole test suite and note the result: `uv run python -m unittest discover -s tests -t .`

## What to collect

Read the resume first. Then ask for the rest in one message.

| Ask for | Used in |
|---|---|
| Resume | Everything below |
| Job titles they want, and titles they never want | Part 2, titles |
| Fields they want or refuse: construction, clinical, hardware, sales and so on | Part 2, titles |
| Years of experience that count for those titles, and whether "Senior" or "Lead" is right for them | Part 2, level |
| Graduation month, if they are a recent graduate | Part 2, level |
| Cities, remote or not. Knock lists US jobs only | Part 2, places |
| US citizen or green card, OPT (and is the degree STEM), or needs H-1B | Part 2, visa |
| Whether very small companies are fine, and companies to leave out | Part 2, order |
| The contact email to give the SEC with each lookup (required, see step 1.2) | Part 1 |
| Mac chip, macOS version, free space, and whether it stays open on weekdays | new-mac.md |
| **Only for emails:** | |
| Three work stories with real numbers: what was wrong, what they did, what changed | Part 3, facts |
| Five or more emails or messages they wrote themselves | Part 3, voice |
| The name, links and phone number for their signature | Part 3, signature |
| The Gmail address to send from | Part 3, account |
| People and companies they already contacted, and anyone never to contact | Part 3, before the first draft |
| Who they want to reach: recruiters, heads of a team, peers | Part 3, who to contact |

They type passwords, keys and tokens into the site or the app that needs them, never into the chat.

## Part 1. Who this copy is for

### 1.1 See that everything is off

```sh
uv run python -m outreach.deploy plan
uv run python -m outreach.first_drafter run
uv run python -c "from outreach.owner import unfilled; print('\n'.join(unfilled()))"
ls ~/Library/Application\ Support/outreach-mail
```

**Check:**

- `plan` lists `api`, `crawl`, `sources` and `needs-you`, and no `sender` or drafter. "Install would refuse" is fine for now.
- The second command says that the drafter is off.
- The third names the files that still hold a `FILL_IN`.
- The last says "No such file or directory", which means no Gmail sign-in is on this Mac.

If something else shows up, stop and find out why before you go on.

What holds it off, so you do not undo it by accident:

| What | Where |
|---|---|
| Which background jobs the installer sees | `OFF` in `outreach/deploy/jobs.py` |
| Whether an email account may send | `sends = false` in `outreach/sending/config.toml` |
| The two drafting jobs | `enabled = false` in `outreach/first_drafter/config.toml` and `outreach/followup_drafter/config.toml` |
| Any draft at all, by a job or by Claude | `outreach/owner.py`, while a `FILL_IN` is left |

Do not use `install --skip` to keep a job off. A later plain `install` would load it.

### 1.2 Replace the contact for the SEC (required)

`SEC_USER_AGENT` in `outreach/sources/formd.py` (line 73) **still holds the previous owner's contact email**. Replace it before the first SEC lookup or job run. Do it now, in Part 1, before any background job is turned on.

The daily `sources` job reads public SEC files and sends this text with each request, because the SEC asks automated readers for a contact. Nothing stops the job from sending the old one, so do not skip this step.

1. Ask the person which contact of theirs to use.
2. Change only the text between the quotes to `outreach-research` plus that contact. Never copy the old address into a commit message, a doc or the chat.

If they do not want to give a contact, still take the old one out: write `outreach-research FILL_IN` between the quotes. Knock then skips the SEC step each day and goes without one small source of companies. Everything else runs.

**Check:** the line holds their contact or `FILL_IN`, and `uv run python -m unittest tests.test_formd tests.test_sources_cli` passes. Then delete the "Setup must do this" line from `CLAUDE.md` and the sentence about the contact email from `README.md`.

### 1.3 Write down who and what

- `owner/owner.toml`: their name, the one link for their signature, and what they do and want in a few words.
- `docs/decisions.md`: replace each `FILL_IN` in the first table with their answers. Add a line to the log with the date.
- `README.md` and `CLAUDE.md` speak of "the owner" and need no other change than the one in step 1.2.

### 1.4 Turn on more jobs, if they need them

In `OFF` in `outreach/deploy/jobs.py`, delete the line of a job to turn it on:

| Job | For |
|---|---|
| `com.knock.outreach-everify` | Someone on OPT who needs an E-Verify employer for the STEM extension |
| `com.knock.outreach-h1b` | Someone who needs H-1B, once the USCIS files are there (2.3) |
| `com.knock.outreach-leads` | Someone who wants startup engineering jobs. Also set `enabled = true` in `outreach/leads/config.toml` |

Update the table in `CLAUDE.md` when you change the list. Leave the others off. To turn a loaded job off later, run `uv run python -m outreach.deploy rollback` before you add its line back, or it keeps running unseen.

Commit Part 1 by itself. The app can still show "Sending" at the bottom left. That only means nobody pressed Pause. With no sender job and no sign-in, nothing goes out.

## Part 2. The job board

Order matters. Loading a board saves it only when an open US job on it has a title that fits, and a board that fails is not read again for 30 days. The text of a job is saved only when its title fits. So set the titles first.

### 2.1 Titles

File: `outreach/rules/config.toml`.

| Key | What it does | What to put |
|---|---|---|
| `[title] engineering` | A title must contain one of these, or the job is hidden everywhere | Their titles, singular and plural. Replace the whole list |
| `[title] software_titles` | A title not in here is judged by how much software its text mentions, and is often hidden | The same list |
| `[role] software_core` | Puts the job on the main list instead of Other roles | The same list |
| `[role] ai`, `out_unless_core`, `allowed` | More software titles | `[]`, unless they want them |
| `[role] out_always` | Sends a job to Other roles, whatever else its title says | Remove the words they want. For managers: `implementation`, `professional services`, `customer success` |
| `[title] off_lane` | Hides a job with one of these words | Remove the fields they want, such as `construction`, `clinical` or `hardware`. Add titles they never want |
| `[title] manager` | Says "manager" means a senior job | `[]` when they are a manager |
| `[title] level_nouns` | Words that can carry a level, as in "Manager II". Single words only | `manager`, `coordinator`, `owner`, `master`, or the nouns in their titles |
| `[years] experience_words` | "3 years" counts only when one of these follows it | Add words from their field, such as `management`, `project`, `program`, `product`, `delivery` |

The stored name stays `software` for the main list. It is only a label in the database.

This list was tested for project, program and product managers. Use it in all three title keys:

```toml
[
  "project manager", "project managers", "program manager", "program managers", "product manager", "product managers",
  "project management", "program management", "product management", "project coordinator", "program coordinator",
  "project lead", "program lead", "scrum master", "product owner", "delivery manager", "pmo", "tpm",
]
```

Then open `outreach/rules/list_level.py`, line 11, and delete `manager|` from the pattern if they are a manager. That word is fixed in the code there.

### 2.2 Level

Same file.

| Key | What it does | What to put |
|---|---|---|
| `[candidate] max_years_fit` | A job asking this many years or fewer is their level | Their years of experience |
| `[candidate] max_years_asked` | The upper edge of their range | One more than that |
| `[candidate] graduated` | The month they finished their last degree. It ships as an example | Their month |
| `[title] senior` | Words that make a job too senior. Knock does not list those jobs at all | Remove each word that is fine for them, such as `senior`, `sr`, `lead` and `mid level` for someone open to senior titles. Remove the same words from the pattern in `list_level.py` |

For someone past their first job, also look at `EARLY_CAREER_TIERS` and `EARLY_CAREER_MAX_YEARS` in `outreach/ranking/roles.py`, lines 34 to 36, and `[live_role.tier_values]` in `outreach/ranking/config.toml`. They push new graduate jobs to the top.

### 2.3 Visa

| Their case | What to change |
|---|---|
| **US citizen** | Knock hides every job that asks for citizenship or a clearance. In `outreach/rules/decide.py`, in `decide()`, replace `citizen, citizen_quote = citizenship_required(body, cfg)` with `citizen, citizen_quote = False, ""`. Then do the next row too |
| **Green card, or no sponsorship needed** | Leave the `h1b` and `everify` jobs off, and do not run `fetch lca` or `discover lca`. With no visa data loaded, the visa points in the ranking stay at zero. In `outreach/ranking/config.toml` set `posting_sponsors = 0.1`. The loader refuses 0 |
| **OPT** | Keep the citizenship rule. Turn on the `everify` job (1.4), because a STEM extension needs an E-Verify employer |
| **Needs H-1B** | Turn on the `h1b` job (1.4). Build the H-1B list as `outreach/h1b/__init__.py` describes: they download the USCIS files by hand into `~/Library/Application Support/outreach/sources/h1b-uscis`, then run `python -m outreach.h1b build`. Without those files the job fails, so leave it out until then. The other visa data (`outreach/sources/lca.py` and `lca.toml`) counts only computer jobs, codes that start with 15. Project management specialists are 13-1082, so change that for them |

A permanent resident can take some jobs that ask for a "US person" but not ones that ask for a citizen. Keep the citizenship rule for them, and tell them it also hides the "US person" jobs.

### 2.4 Places

Knock lists only US jobs and unclear ones, using `[location]` in `outreach/rules/config.toml`. It has no filter for cities. If they want one city only, say so before you start, because that needs new code.

### 2.5 Sources and order

| File | Today | Change |
|---|---|---|
| `outreach/sources/freehire.toml` | Asks for junior software jobs | For other fields, set both `enabled` lines to `false`: the top one and the one under `[jobs]` |
| `outreach/pipeline/config.toml`, `[simplify]` | New graduate software list | `enabled = false` for other fields |
| `outreach/sources/hn.toml` | Hacker News hiring posts, mostly startups | Keep. The title rules filter it |
| `outreach/ranking/config.toml` | Big companies first, then visa history | Keep at first. The loader checks how the weights relate, so change one at a time and run the check below |
| Same file, `[hide] tiny_at_most` | Hides companies with 10 or fewer people | `0` if they are happy with very small companies |
| `outreach/ranking/wages.toml` | Software pay levels | Leave. It only adds a few points |

**Check:** `uv run python -c "import outreach.ranking.config as c; c.load_ranker_config(); print('ok')"`. If the name has changed, `grep "^def load" outreach/ranking/config.py` shows it.

### 2.6 Words on the screen

None of these change what is listed, so they can wait.

| File | Words |
|---|---|
| `web/src/routes/browse/index.tsx`, lines 60 to 80 | "New grad", "SDE 1", "SDE 2", and the H-1B chips |
| `web/src/routes/company/tabs/overview.tsx`, line 72 | "new grad rules" |
| `web/src/routes/today/interviews.tsx`, line 139 | A link that opens interview notes in the Obsidian app, from a vault named `owner`. Remove it if they do not use Obsidian |

Build again after changing them: `cd web && pnpm build`.

### Check for Part 2

Save this as `.context/titles.py`, put their titles in it, and run `PYTHONPATH=. uv run python .context/titles.py`.

```python
from outreach.rules import PostingInput, decide

TITLES = ["Project Manager", "Senior Project Manager", "Program Manager", "Product Manager", "Scrum Master",
          "Project Manager, Construction", "Software Engineer"]
BODY = ("You will plan and run projects, own the schedule, budget and scope, and report progress to stakeholders. "
        "You will manage risks and keep the plan up to date. Requirements: {y}+ years of project management "
        "experience, strong written communication, and experience with Agile delivery. ") * 2

for title in TITLES:
    row = [title]
    for years in (None, 2, 5):
        d = decide(PostingInput(title, BODY.format(y=years) if years else "", "Boston, MA"))
        row.append(d.level_state if d.lane == "engineering" else "hidden: " + d.lane)
    print(" | ".join(row), "|", d.role)

d = decide(PostingInput(TITLES[0], BODY.format(y=2) + " Must be a U.S. citizen.", "Reston, VA"))
print("hidden because it asks for a citizen:", d.citizenship)
```

The columns are the title, then the answer with no job text, with 2 years asked and with 5 years asked, then the list it goes to. `fit` is their level, `uncertain` means the level is not stated, and `reject` is too senior. `software` is the main list.

In our test, with the list above and `max_years_fit = 2`:

| Title | No text | 2 years | 5 years |
|---|---|---|---|
| Project, Program or Product Manager, Scrum Master | uncertain | fit | reject |
| Associate or Junior Project Manager | fit | fit | reject |
| Senior Project Manager | reject | reject | reject |
| Construction Project Manager | hidden | hidden | hidden |
| Software Engineer | hidden | hidden | hidden |

With `max_years_fit = 5` and "senior" and "lead" removed, Senior Project Manager became `fit` at 5 years.

Show the person this table for their own titles and get their OK. Then go on with step 6 of new-mac.md.

### Tests that turn red, and why

The whole suite was run in this copy before it was shared ([What was tested](new-mac.md#what-was-tested)). Many tests check the software titles. After the changes in Part 2, these files failed in our test:

`test_rules_config`, `test_rules_decide`, `test_rules_misfires`, `test_rules_rebuild`, `test_rules_role`, `test_rules_title`, `test_sources_ats_seed`, `test_sources_feed_seed`, `test_pipeline_joblist_big_seen`, `test_pipeline_simplify_feed`, `test_ranking_hide`

That was a run of the related files, so a few others may fail too. Do not change the rules back to make a test pass. Read each new failure. If it checks a title or a switch you changed on purpose, update that test. If it fails for another reason, you broke something.

## Part 3. Emails

Start only when the person asks. Keep `sends = false` and the sender off until 3.6.

### 3.1 How they write

Write these files from their own messages and answers. `owner/README.md` lists them all.

| File | What goes in it |
|---|---|
| `owner/voice/how-i-write.md`, `my-rules.md`, `outreach-voice.md` | How they write, words they use, words they never use, and two or three of their real emails. All three must exist and hold text |
| `owner/voice/stories.md` | Three work stories, with only true numbers |
| `owner/banned_phrases.txt` | It ships with a short list. Add phrases they would never say. An empty or missing file blocks every draft |
| `owner/contacted.txt` | People they already contacted, one per line. Optional. The `contact_check` tool reads it |

These files go into git, so the repo has to be their own private one (step 3 of new-mac.md).

### 3.2 Facts and signature

- `mail/me.md` is a form. Fill it from the resume and the stories, keep its headings, and give a source for each line, such as `[resume]` or `(told me, 2027-01-05)`. Leave visa and work permit out of the facts, even "no sponsorship needed", because no email may mention them. Keep `## Open questions` below every fact, because drafts see nothing from there down. The person reads every line and says it is true.
- `owner/owner.toml`: all three lines. The signature is the name and the link. The link can be a site or a LinkedIn profile.
- If they want a phone number in the signature, they write the whole signature themselves in `~/Library/Application Support/outreach/signature.txt`. Do not ask for the phone number in the chat.
- `outreach/sending/config.toml`: `from_name`, and the `address` in the `[[account]]` block. Remove both `FILL_IN` notes and keep `sends = false`.

**Check:** `uv run python -c "from outreach.owner import unfilled; print('\n'.join(unfilled()) or 'all filled in')"` prints "all filled in". From this moment Claude can write drafts here.

### 3.3 Words from their field

| File | What it holds now | What to change |
|---|---|---|
| `outreach/drafts/checks.py`, `HIRING_WORDS` and `TITLE_STOP_WORDS` | Words from software titles | Add words from their titles |
| `outreach/plan/config.toml`, `extra_banned` | Ways of asking for a referral that a LinkedIn note may not use | Add phrases that do not fit them |
| `outreach/first_drafter/prompt.md`, `outreach/followup_drafter/prompt.md`, `.claude/skills/cold-email/SKILL.md` | General rules, with a few examples from software | Read them once. Change an example that would mislead a draft in their field. Keep the output format, the checks and the "never do" rules |

### 3.4 The Knock tools for Claude

`uv run python -m outreach.mcp --print-registration` prints one command. The person runs it in `~/Knock`. New Claude Code sessions there can then read Knock and save drafts. No tool can approve or send.

### 3.5 Who to contact

File: `outreach/mcp/tools/picking.py`, `role_of()` and `ORDER`. Today it picks founders, engineering managers, engineers and recruiters, and it refuses project, program and product managers.

For a project, program or product manager, this was tested:

1. Replace the block that starts `if _has(t, "program manager", "project manager"` with:

```python
    if _has(t, "customer success"):
        return "not on the team"
    if _has(t, "program manager", "project manager", "product manager", "product owner", "scrum master", "tpm",
            "project coordinator", "program coordinator") and not _has(t, "head", "director", "vp", "vice president"):
        return Role("engineer", "engineer", 0, False)  # a peer: the stored word stays "engineer"
```

2. Delete the last rule before the final `return`, the two lines that start `if _has(t, "engineer", "developer"`. Without this, software engineers still count as peers.
3. Replace the words in `eng = _has(...)` with:

```python
    eng = _has(t, "program", "programs", "project", "projects", "product", "pmo", "delivery", "operations",
               "transformation")
```

It then picked "Head of PMO", "Director, Program Management" and "Delivery Manager" as managers, "Project Manager" as a peer, and refused "Engineering Manager" and "Software Engineer". Six tests in `test_mcp_pick_people` fail after this, because they check engineering titles. Update them.

Also change the title words under `[route]` in `outreach/plan/config.toml`.

One email account serves every company. Do not run `python -m outreach.sending reopen` or `catchup` in this copy. They repaired one old setup.

### 3.6 Gmail sign-in, then a slow start

The person does this with you, in their own Google account:

1. In [Google Cloud](https://console.cloud.google.com), create a project and turn on the Gmail API.
2. Set up the sign-in screen. Choose the user type **Personal** if Google offers it. [Google says](https://support.google.com/cloud/answer/15549945) a Personal project needs no review, shows no warning screen and does not sign out after 7 days. It cannot be changed later.
3. Create an OAuth client of type **Desktop app** and download its file.
4. Save it as `~/Library/Application Support/outreach-mail/client_secret.json`. Keep it out of the chat and out of git.
5. In `~/Knock`, the person runs `uv run python -m outreach.sending auth`, then `uv run python -m outreach.sending whoami`. It must print their address.

**Not confirmed:** Knock asks for two permissions, `gmail.send` and `gmail.metadata`, and [Google rates the second as restricted](https://developers.google.com/workspace/gmail/api/auth/scopes). Google's pages do not say whether a Personal project may use a restricted one. Only a real sign-in can show it. If Google refuses, use the type **External** and set it to "In production" without review. They then see a warning screen once, and it is limited to 100 users, which is enough for one. Do not stay in "Testing", because the sign-in stops after 7 days.

Then, one thing at a time:

1. Do not load anyone they already contacted, or anyone they never want to contact. The nightly drafter writes to the people loaded in Knock, and it does not read `contacted.txt`.
2. Set `loaded_since = ""` or the day they start in `outreach/first_drafter/config.toml`. Check the `holidays` list in `outreach/sending/config.toml`. From the `faster_from` date the waits between emails get shorter for every account. The daily limit does not change, because only an account with `faster_ramp_ceiling` gets a higher one.
3. Set `enabled = true` for the first drafter, take its line out of `OFF` in `jobs.py`, and run `python -m outreach.deploy install`. It drafts at 5am. The person reads each draft but approves none yet. Fix the voice files and the prompt until they would send it as it is.
4. Go through this list with the person: every item in 3.1 to 3.5 is done, the check in 3.2 says "all filled in", the signature is theirs, `from_name` is theirs, and `whoami` prints their address.
5. Check that the Outbox holds no approved email. Then set `sends = true`, take the sender's line out of `OFF` in `jobs.py`, and run `python -m outreach.deploy install` in `~/Knock`. If they pressed Pause earlier, they press Resume.
6. Send one test before anything else. Add the person themselves as a contact, with a second address of theirs, through the `add_people` tool, and save a draft for it. They approve only that one email and read what arrives: name, address, signature and links.
7. Then real emails. Turn the follow-up drafter on too, the same way as the first one. Knock starts at 15 a day for a new account and goes up by 3 after each good day, to 40. Fewer is fine. They approve each one.

Drafting and reading use their Claude plan's limits, so lower `max_per_run` in the drafter settings if they run out.

## When you are done

Tell the person, in plain words:

- what now runs in the background, and what is off
- the title table, and what the board showed on the first day
- which tests fail, and why
- which `FILL_IN` lines are left, if any
- how to stop everything: `cd ~/Knock && uv run python -m outreach.deploy rollback`

Write the same in `docs/decisions.md`, with the date, so the next agent knows.
