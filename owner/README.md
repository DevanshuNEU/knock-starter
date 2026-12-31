# The owner's files

Everything Knock knows about the person it works for starts here. Replace each `FILL_IN`. While one is left, Knock writes no drafts and blocks any draft it is given.

| File | What goes in it |
|---|---|
| `owner.toml` | Name, one link for the signature, and what they do |
| `voice/how-i-write.md`, `voice/my-rules.md`, `voice/outreach-voice.md` | How they write. All three are needed for drafts |
| `voice/stories.md` | True work stories |
| `banned_phrases.txt` | Phrases no draft may use. It ships with a short starter list |
| `../mail/me.md` | The facts drafts may use |
| `../outreach/sending/config.toml` | The sending name and email account |

These may also go here. Knock works without them: `contacted.txt` (people already contacted, one per line) and `interview-prep/companies/` (one folder per company they interview with).

The signature with a phone number goes in `~/Library/Application Support/outreach/signature.txt`, outside this repo.

To see what is still missing: `uv run python -c "from outreach.owner import unfilled; print('\n'.join(unfilled()) or 'all filled in')"`
