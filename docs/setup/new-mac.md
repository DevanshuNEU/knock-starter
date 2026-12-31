# Set up Knock on a new Mac

This guide puts Knock on a person's Mac, starting from nothing. It sets up the job board first. Emails come later, and only if the person wants them.

Do the steps in order. You type steps 1 to 5. From step 5 on, the agents in Conductor can do the work with you, using [the agents' guide](adapt-to-a-new-person.md).

## Before you start

**The Mac.** Use one with an Apple chip (M1 or later) and macOS 15 or later. [Homebrew](https://brew.sh) supports only macOS 15 and newer. An Intel Mac may work, but one package has to be compiled there, and nobody has tried it. Keep 15 to 20 GB free, because one full database grew to 2.8 GB in about two months. 8 GB of memory should be enough, but that is untested.

**Accounts.** They need a GitHub account and a Claude plan. Conductor checks for both when it first opens. A Gmail account is only for the email part.

**Cost.**

| Item | Cost | Needed for |
|---|---|---|
| Knock, GitHub, Homebrew | $0 | Everything |
| Claude Pro, which includes Claude Code | [$20 a month, or $200 for a year](https://claude.com/pricing) | The agents that fit the copy, and drafting emails |
| Google Cloud project and Gmail | $0 | Emails |
| Apollo, to look up work addresses | Free plan, or a paid one. Check [their pricing page](https://www.apollo.io/pricing) | Emails, optional |

The job board makes no AI calls, so it costs nothing once it is set up.

**What is in this copy.** The code, the tests and the guides. No jobs, contacts, emails or sign-ins. One line still holds the previous owner's contact email, and step 5 replaces it. Every other place that needs the new person's details says `FILL_IN`. While one is left, Knock writes no drafts, and sending is off.

## 1. Install the tools

Open Terminal and paste these one at a time.

```sh
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

It asks for the Mac's password and installs Apple's command line tools too. At the end it prints two or three lines under "Next steps". Paste those as well, or the `brew` command will not be found.

```sh
brew install python@3.14 uv gh
touch ~/.zshrc
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.42.0/install.sh | bash
```

Close Terminal and open a new window. Then:

```sh
nvm install 20.19.5
npm install -g pnpm@10.28.1
```

Use nvm for Node. Knock needs Node 20.19, and Homebrew no longer installs version 20.

Install [Claude Code](https://code.claude.com/docs/en/setup) and [Conductor](https://www.conductor.build/docs/installation), then sign in:

```sh
gh auth login
claude /login
```

**You should see** what the notes on the right say, with no "command not found".

```sh
/opt/homebrew/bin/python3 --version   # Python 3.14.x
uv --version
node --version                        # v20.19.5
pnpm --version                        # 10.28.1
gh auth status                        # Logged in to github.com
claude --version
```

If the first line shows another version, see [Common problems](#common-problems).

## 2. Put the code in `~/Knock`

Use exactly this folder. macOS protects the Desktop and Documents folders, and background jobs may be blocked there.

```sh
gh repo clone OWNER/knock-starter ~/Knock
cd ~/Knock
git log --oneline
```

Replace `OWNER` with the GitHub account that shared this copy. **You should see** one commit. "Could not resolve to a Repository" means that `gh` is signed in to an account that cannot see it.

## 3. Give the person their own private repo

Their name, facts and choices will be saved in this copy. Keep them out of the repo you cloned from. Sign `gh` in to **their** GitHub account first (`gh auth login`), then:

```sh
git config user.name "THEIR NAME"
git config user.email "THEIR EMAIL"
git remote remove origin
gh repo create knock --private --source . --remote origin --push
```

**You should see** their own account in both lines when you run `git remote -v`.

## 4. Install the packages

```sh
cd ~/Knock
uv venv --python /opt/homebrew/bin/python3
uv sync
(cd web && pnpm install --frozen-lockfile && pnpm build)
```

**You should see** `dist/index.html` in a list of built files, then "built in" and a time. A warning about large chunks is normal.

Check that it runs, using a scratch database:

```sh
mkdir -p .context/scratch
export OUTREACH_DB="$PWD/.context/scratch/outreach.db" OUTREACH_API_PORT=3190
uv run python -m outreach.install
uv run python -m outreach.api
```

**You should see** "store at version 38" (or higher), then "Uvicorn running on http://127.0.0.1:3190". Open that address. The Jobs page shows zero jobs.

Press Control and C to stop it, then close this Terminal window. That forgets the scratch settings.

## 5. Fit the copy to the new person

Open `~/Knock` as a project in Conductor, start a workspace, and paste [the first prompt](first-prompt.md) with the resume attached.

The agents then do Part 1 and Part 2 of [their guide](adapt-to-a-new-person.md). Part 1 checks that nothing can be drafted or sent, and fills in who the person is. Part 2 sets the job titles, years, places and visa rules.

**Required in Part 1: the SEC contact.** `SEC_USER_AGENT` in `outreach/sources/formd.py` (line 73) still holds the previous owner's contact email. The agent must replace it with the new owner's contact before the first SEC lookup or job run, as [step 1.2 of its guide](adapt-to-a-new-person.md#12-replace-the-contact-for-the-sec-required) says. Ask whether it is done before you go on to step 6.

**Do not load any job boards before Part 2 is done.** Knock skips a board for 30 days when none of its titles fit. With the software titles still in place, it would skip most of the boards they need.

A Conductor workspace is a separate folder on its own branch. When the work there is finished and committed, bring it into the real folder:

```sh
cd ~/Knock
git merge --ff-only THE-WORKSPACE-BRANCH
git push
```

**You should see** "Fast-forward" and the changed files. Everything from here on runs in `~/Knock`.

## 6. Create the real, empty store

```sh
cd ~/Knock
uv run python -m outreach.install
```

**You should see** "store at version 38" (or higher) and "0 postings decided". The file is `~/Library/Application Support/outreach/outreach.db`. It has no companies, people or emails in it.

## 7. Load a few boards

Start small.

```sh
uv run python -m outreach.sources fetch stapply
uv run python -m outreach.sources seed-ats --ats ashby --limit 25
```

The first command downloads public lists of job boards, and can take a few minutes. The second opens 25 of those boards and keeps the ones with an open US job whose title fits.

**You should see** a short report. `promoted` is how many boards it kept. In our test with project, program and product manager titles it kept 7 of 25. If it kept none, go back to the title check in Part 2, then start the store again as step 8 shows.

## 8. Read those boards and look

```sh
uv run python -m outreach.crawl tick
uv run python -m outreach.api
```

The first command reads the boards. **You should see** a line that starts with "read_boards run" and says how many jobs are new. It can end with "icims test failed", which is normal while that job site is down.

The second starts the app. Open http://127.0.0.1:3100/jobs and click **Any time**, because the page shows only the last 30 days at first. Look in **Your level** and in **Higher levels**.

**You should see** jobs with the right kind of titles. If they are wrong, fix the rules now, while the store is small. Press Control and C before the next step.

After any change to the titles, start with a new store, because Knock would skip the boards it already turned down. Only do this while the store holds nothing you want to keep:

```sh
mkdir -p ~/Knock-backups/first-try
mv ~/Library/Application\ Support/outreach/outreach.db* ~/Knock-backups/first-try/
```

Then do steps 6, 7 and 8 again. The board lists from step 7 are still there, so skip the `fetch` line.

## 9. Load all the boards

```sh
uv run python -m outreach.sources seed-ats
```

This checks about 11,900 boards. In our test 25 boards took 4 seconds, so allow at least half an hour, and probably more. Keep the lid open. If it stops, run the same command again and it goes on from where it was.

This full run matters. After it, Knock tops the list up once a week by itself.

**You should see** a report with `left` at 0. If `errors` is above 0, run it once more.

## 10. Start the background jobs

Do not go on until the agent has said that the SEC contact from step 5 is replaced. The `sources` job uses it.

The sender and the drafting jobs are off in this copy. Check that too:

```sh
uv run python -m outreach.deploy plan
```

**You should see** `api`, `crawl`, `sources` and `needs-you`, plus `h1b` and `everify` only if visa sponsorship matters to them. If you see `sender`, stop: someone took it out of `OFF` in `outreach/deploy/jobs.py` too early.

```sh
uv run python -m outreach.deploy install
uv run python -m outreach.deploy status
```

**You should see** each of those jobs as "loaded, plist present". The four at the bottom (`mail-sender`, `mail-server`, `dashboard` and `refresh`) belong to an older system that is not in this copy, and say "not loaded".

Now http://127.0.0.1:3100 works without Terminal, also after a restart. macOS may show a notice that Knock can run in the background. Leave it on.

| Job | When | What it does |
|---|---|---|
| `api` | Always | Runs the app |
| `crawl` | Every 5 minutes | Reads job boards |
| `sources` | 6:30am daily | Finds new companies and boards |
| `needs-you` | Every 30 minutes | Collects questions for the person |
| `everify` | Every 2 hours | Looks up E-Verify, at most 20 companies a day |
| `h1b` | 6:50am daily | Rebuilds the H-1B list |

Jobs do not run while the Mac sleeps. They catch up when it wakes.

Check again the next day: `~/Library/Logs/outreach/` has a log per job, and new jobs show on the Jobs page.

## 11. Emails, later

Only start this once they are happy with the job board. The agents do Part 3 of [their guide](adapt-to-a-new-person.md). The person has to:

1. Check their fact file, and write their own signature.
2. Make their own Google Cloud project and sign in with their own Gmail. Never use someone else's client file.
3. Read each draft in the Outbox and click Approve on the ones they like.

Sending needs the Mac awake and online on weekdays from 8am to 5pm in the reader's time zone. Closing the lid stops it.

## Backups

Nothing in this repo makes backups. This makes one while the app runs:

```sh
mkdir -p ~/Knock-backups
sqlite3 ~/Library/Application\ Support/outreach/outreach.db ".backup '$HOME/Knock-backups/outreach-$(date +%F).db'"
```

## Updates

This copy is separate from the one it was made from. A fix made there does not reach this Mac by itself. To bring one over, ask an agent to look at that one fix and make the same change here.

After any update, in `~/Knock`:

```sh
uv sync
uv run python -m outreach.install
(cd web && pnpm install --frozen-lockfile && pnpm build)
launchctl kickstart -k gui/$(id -u)/com.knock.outreach-api
```

Run `uv run python -m outreach.deploy plan` too, **before** any `install`, and check that an update did not bring the sender back.

## Common problems

| What you see | What to do |
|---|---|
| "only runs from the live checkout" | You are not in `~/Knock`. Run `pwd` |
| The page at port 3100 does not open | Look at the end of `~/Library/Logs/outreach/api.log`. Often the store needs step 6 |
| "address already in use" | The app is already running in the background or in another window. Use that one |
| `python3` is not 3.14 | Run `brew install python@3.14`, then `ls -l /opt/homebrew/bin/python3`. If Homebrew has moved on to a newer Python, use `/opt/homebrew/bin/python3.14` in step 4 and in `.conductor/settings.toml` |
| "Unsupported engine" from pnpm | You have the wrong Node. Run `nvm install 20.19.5 && nvm use 20.19.5` |
| `command not found: nvm` | Open a new Terminal window. If it still fails, run the nvm install line again |
| The Jobs page is empty | Click **Any time** and look in **Higher levels**. Then check that boards were loaded |
| You changed the rules and the page looks the same | The next crawl decides every job again. Then restart the app with the `kickstart` line above |
| Job alerts from Workday are missing | Knock sends Workday nothing until January 6, 2027. Many big companies use Workday, so expect gaps |
| "Install would refuse" | Read the lines under it. They name the missing file or step |

## Pause it or undo it

**Stop all background jobs.** This keeps all data.

```sh
cd ~/Knock && uv run python -m outreach.deploy rollback
```

It stops the jobs. Then it prints errors about old jobs named `mail-sender`, `mail-server`, `dashboard` and `refresh`, and a line about unpausing an old sender. Those belong to the older system and never existed on this Mac, so ignore them. Run `status` to check that nothing is loaded. `install` turns the jobs back on.

**Remove Knock.** Stop the jobs first, and make a backup if they may want the data. Then drag these to the Trash:

- `~/Knock`
- `~/Library/Application Support/outreach` (all jobs, notes and history)
- `~/Library/Application Support/outreach-mail`, if they signed in to Gmail
- `~/Library/Logs/outreach`
- the `com.knock.outreach-*` files in `~/Library/LaunchAgents`

If they signed in to Gmail, also remove Knock's access at https://myaccount.google.com/connections.

## What was tested

On December 30, 2026, an agent followed this guide from this copy, on a Mac with an Apple chip and macOS 15. It used an empty home folder, its own port and its own job store. A stand-in took the place of the part of macOS that runs background jobs, so no real job was loaded.

**What worked**

- Installing the packages, building the page, and opening it with an empty job list.
- `plan` listed only `api`, `crawl`, `sources` and `needs-you`. Both drafting jobs said they were off, and the check named every placeholder still to fill in.
- Loading 25 job boards took about 3 seconds and kept 7. One crawl read those 7 boards and added 114 jobs in under 2 minutes. It also printed "icims test failed", which does not matter here.
- `install`, `status`, the backup and `rollback`, all against the stand-in.
- The tests. Of 9,080 Python tests, 9,077 passed and 3 were skipped. All 1,228 web tests and all 47 browser tests passed.

**What nobody has tested yet**

- A Mac fresh from the box, and installing Homebrew, nvm and Conductor on it.
- Loading every job board, which takes much longer than 25.
- The background jobs running for real, and starting again after a restart.
- Signing in to Gmail and sending. Sending is off in this copy.
