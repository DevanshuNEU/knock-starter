# Decisions

What is in force in this copy. When a doc or a comment disagrees with this file, this file wins. Comments in the code call it `#9`.

Add a line at the bottom when the owner decides something, with the date and their words. Change the rule above it in the same commit.

## The owner's choices

FILL_IN each line with the owner. Agents ask, they never choose for the owner.

| Question | Answer |
|---|---|
| Job titles wanted, and never wanted | FILL_IN |
| Years of experience that count | FILL_IN |
| Places | FILL_IN |
| Citizen, green card, OPT or needs H-1B | FILL_IN |
| Very small companies: fine or not | FILL_IN |
| Emails: not now, or yes | FILL_IN |
| Who to write to | FILL_IN |
| Apollo credits: may agents spend them, and how many per company | Not without the owner's yes. FILL_IN |

## Rules that came with this copy

**Emails**

- The owner approves every email. No agent and no job approves one.
- One draft per person, at most 120 words, plain text, exactly 2 links: one in the body, and the owner's own link in the signature.
- Facts only from `mail/me.md` or from the owner. No visa or sponsorship talk in any email.
- An address is used only when the owner gave it, Apollo verified it, or the person publishes it. It is never guessed.
- One follow-up, 7 business days after the first email. First emails go before follow-ups.
- A reply holds every other email to that company until the owner decides.
- A person who says no, or asks to stop, is never written to again.

**Sending.** The numbers are in `outreach/sending/config.toml`.

- Weekdays, 08:00 to 17:00 in the reader's time zone.
- A new account starts at 15 emails a day and grows by 3 after each good day, to 40.
- How many people a day at one company depends on its size: 2 at a small one, up to 30 above 1,000 people.
- Bounces and Gmail warnings slow the account down or pause it.

**Job list**

- Code decides whether a job fits, not AI. The words are in `outreach/rules/config.toml`.
- US jobs, and jobs whose place is unclear.
- "No sponsorship" in a posting is shown as a flag and hides nothing. Citizenship and clearance wording hides that job.

**Reading other sites**

- Follow each site's robots.txt, wait between requests, and stop at the first refusal.
- Never read linkedin.com or x.com pages.
- Workday job sites get no requests before January 6, 2027. The date is in `outreach/crawl/config.toml`.

## Log

| Date | Decision |
|---|---|
