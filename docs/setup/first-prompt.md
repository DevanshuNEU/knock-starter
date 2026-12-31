# The first prompt for the new Mac

Do steps 1 to 4 of [Set up Knock on a new Mac](new-mac.md) first. Then open `~/Knock` as a project in Conductor, start a workspace, attach the person's resume, and paste this. Fill in the four lines at the top.

```text
Who this copy of Knock is for: <name>
Jobs they want: <titles, industries, cities or remote>
Visa: <US citizen or green card / OPT / needs H-1B>
Emails: <job board only for now / job board, then emails>

This repo is a clean copy of Knock, a job search app for one person. It holds nothing about that person yet.
Fit it to the person named above. Their resume is attached.

Read CLAUDE.md, then docs/setup/adapt-to-a-new-person.md in full, and follow that guide from the top. The steps for
the Mac are in docs/setup/new-mac.md.

Work in this order:
1. Compare the resume with "What to collect". Ask me for what is missing, in one message. Never guess a fact.
2. Do Part 1 (who this copy is for) and show me its check.
3. Required, before the first SEC lookup or job run: SEC_USER_AGENT in outreach/sources/formd.py (line 73) still holds
   the previous owner's contact email. Ask me which contact to use, replace it as step 1.2 of the guide says, and tell
   me when it is done. Never repeat the old address in the chat, a doc or a commit message.
4. Do Part 2 (the job board). Show me the title table before any board is loaded, and wait for my OK.
5. Do steps 6 to 10 of new-mac.md with me, and tell me what I should see after each one.
Stop there. Part 3 (emails) starts only when I ask for it.

Rules for the whole job:
- Sending and drafting stay off. You never approve or send an email, and you never install or run the sender.
- Never ask me to paste a password, key or token in this chat.
- Never bring in data from another person's Knock: no store, no Gmail folder, no notes.
- Commit only in this copy, and push only to the repo of the person named above.
- Tell me in plain words what you changed, what you checked, and what is left.
```
