"""Founders' hiring posts for the Posts page (#341, #9 founder posts ruling 2026-11-30).

Two sources, both free: DMtheFounder's keyless sample endpoint (`dmtf.py`, polled every 30 minutes by the
`com.knock.outreach-leads` job) and X posts the owner pastes (`xclip.py`, one oEmbed request per paste). `rules.py`
gives each post its verdict, `store.py` owns the `lead_post` table. A post is never a job and never makes a company.
"""
