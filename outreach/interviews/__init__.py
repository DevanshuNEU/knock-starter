"""Interviewing (#349): a mock interview folder in the vault means the owner is interviewing at that company.

Knock reads the folders (`folders`), matches each to the Knock companies it may mean (`match`) and asks him on the
Jobs page, one short question per company (`questions`). Only his yes closes a company as Interviewing, the same way
his own close with reason interview does; his no is remembered so the folder never asks again. Nothing here closes a
company by itself (knock-link ruling, Dec 16).
"""
