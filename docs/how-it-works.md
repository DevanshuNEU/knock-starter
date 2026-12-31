# How Knock works

Knock is one Python program (`outreach/`), one web app (`web/`) and one SQLite file, the store. macOS starts the background jobs on a schedule.

## How a job reaches the Jobs page

1. **`outreach/sources`** reads public lists of employers and job boards each morning. A new company goes into the store with where it came from.
2. It finds the company's job board. A board is kept when an open US job on it has a title that fits. One that does not is looked at again after 30 days.
3. **`outreach/crawl`** reads the boards that are due. It waits between requests to one site, and stops asking a site that refuses. A failed read is stored as an error and never as "no jobs".
4. **`outreach/rules`** decides each job from its title, years, place and visa words. It stores the answer with the sentence it came from. When the rules change, the next crawl decides every job again.
5. **`outreach/pipeline`** builds the list, and **`outreach/ranking`** puts the companies in order.

## How an email goes out

1. The owner picks a job or a person. The Knock tools in `outreach/mcp` find out whether that person or company was contacted before.
2. **`outreach/drafting`** builds the input for the draft in code: the person, the company's facts, `mail/me.md`, the voice files and the limits. It gives that input an id.
3. Claude writes the draft, and `save_draft` accepts it only with that id. **`outreach/drafts/checks.py`** then looks for too many links, banned phrases, unknown numbers, visa talk, placeholders and copies of a colleague's email.
4. The draft waits in the Outbox. The owner reads it and clicks Approve, or not. A blocked draft cannot be approved.
5. **`outreach/sending`** runs every two minutes. It checks everything again, claims one email in the store, sends it, and records what Gmail said. If Gmail gives no clear answer, the email is marked in doubt and is not sent a second time.
6. It also reads the headers of new mail to spot replies and bounces. A reply holds the rest of that company's emails.

## Why it is built this way

- **One store.** Every part reads and writes the same file, so the pages, the jobs and the tools never disagree.
- **An error is not an empty answer.** A board or a mailbox that could not be read says so.
- **One place per rule.** The rules, the checks and the order live in Python. The web app only shows what they decided.
- **Changing the store:** add a numbered file in `outreach/store/migrations/`, and `python -m outreach.install` applies it. Never edit an old one.
- **Every change is recorded** in the `event` table, with who made it.

## Looking inside

```sh
cd ~/Knock
sqlite3 -readonly ~/Library/Application\ Support/outreach/outreach.db ".tables"
uv run python -m outreach.deploy status
```
