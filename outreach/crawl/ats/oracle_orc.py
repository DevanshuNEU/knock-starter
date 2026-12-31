"""Oracle Recruiting Cloud: paged list requests, posting text from a detail request per posting (#21, Task 20).

The token is `host/siteNumber` (`acme.fa.us2.oraclecloud.com/CX_1001`); the site number keeps the case Oracle gives it.
`.../recruitingCEJobRequisitions?...finder=findReqs;siteNumber=S,limit=200,offset=N` answers
`{"items": [{"TotalJobsCount": n, "requisitionList": [...]}]}`. Oracle ignores a top-level `limit` and `offset`, so both
live inside the finder.

A list that may be incomplete is `error` or a partial `ok`, never a whole `ok` (Review Focus 1): the distinct ids
collected are checked against `TotalJobsCount` (not a sum of the pages' sizes), and every loop is bounded: a list
over `_MAX_TOTAL` keeps only its newest (`_newest`), the pages are capped, and a page that brings no new id ends the read. A list that comes up at most
`short_allowed` short (a broken requisition skipped, or Oracle's count one or two ahead of its pages) is a partial
`ok` (#232): what it listed is stored and nothing is closed. A big live board's `TotalJobsCount` drifts while it is
paged (Kroger measured 9928, 9926, 9931 in one read; Albertsons 7547 then 7548): a move within `short_allowed` keeps
the read going as a partial `ok` (the pages are no single snapshot, so nothing is closed). A bigger move is an `error`,
and so is a page that drops to 0 before the rows read come within `short_allowed` of the count; after that, a page of 0
with no rows is the end of the pages (Oracle answers every offset past its last row so; Kroger, 2026-12-22). The list
carries no ETag, so `unchanged` is the id fingerprint.
"""
from __future__ import annotations

import re

from outreach.crawl.ats._common import d10, fetch_list, finish_list, json_body, read_error, safe_token
from outreach.crawl.ats.workday import short_allowed
from outreach.crawl.base import JobRef, ReadResult, Validators
from outreach.crawl.text import html_to_text
from outreach.net import HttpClient, Response

__all__ = ["OracleAdapter"]

_LIST = ("https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
         "&expand=requisitionList&finder=findReqs;siteNumber={site},limit=200,offset={offset}")
# A head read (#251 part 2): the 25 newest postings, by posting date. The sort value is not in Oracle's docs; it was
# measured to answer today's postings first (docs/research/2026-11-09-first-to-see-new-postings.md).
_HEAD = ("https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
         "&expand=requisitionList&finder=findReqs;siteNumber={site},limit=25,offset=0,sortBy=POSTING_DATES_DESC")
_DETAIL = ("https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true"
           "&finder=ById;Id=\"{id}\",siteNumber={site}")
_JOB_URL = "https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{id}"
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+oraclecloud\.com")
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")
_FIELDS = ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")
# Oracle answers no row past offset 10,000 (Marriott, 11,542 postings, 2026-12-26): a longer list is read newest first
# up to here, as a partial read. A total over _ABSURD is no job list and is refused.
_MAX_TOTAL = 10_000
_ABSURD = 100_000
_MAX_PAGES = 100


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _native_id(raw) -> str:
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        return ""
    text = str(raw).strip()
    return text if _SAFE_ID.fullmatch(text) else ""


def _split(token: str) -> tuple[str, str] | None:
    """`(host, site)` for a token that passes the grammar and names an oraclecloud.com host, else None."""
    if not safe_token("oracle_orc", token):
        return None
    host, _, site = token.partition("/")
    return (host, site) if _HOST.fullmatch(host) and _SAFE_ID.fullmatch(site) else None


def _parse(host: str, site: str, item: object) -> JobRef | None:
    """One requisition, or None when it lacks a usable id or a title."""
    if not isinstance(item, dict):
        return None
    native_id, title = _native_id(item.get("Id")), _text(item.get("Title"))
    if not native_id or not title:
        return None
    country = _text(item.get("PrimaryLocationCountry")).upper()
    return JobRef(native_id=native_id, title=title, url=_JOB_URL.format(host=host, site=site, id=native_id),
                  location=_text(item.get("PrimaryLocation")),
                  country=country if len(country) == 2 and country.isalpha() else None,
                  posted_on=d10(item.get("PostedDate")), body=None)


def _page(resp: Response) -> tuple[list, int] | ReadResult:
    """The requisitions and `TotalJobsCount` of one 200 page, or the error read for a page of another shape."""
    data = json_body(resp)
    if isinstance(data, ReadResult):
        return data
    items = data.get("items") if isinstance(data, dict) else None
    first = items[0] if isinstance(items, list) and items else None
    listed = first.get("requisitionList") if isinstance(first, dict) else None
    total = first.get("TotalJobsCount") if isinstance(first, dict) else None
    if not isinstance(listed, list) or isinstance(total, bool) or not isinstance(total, int) or total < 0:
        return read_error("the 200 answer has no requisitionList and TotalJobsCount", status=resp.status)
    return listed, total


class OracleAdapter:
    ats = "oracle_orc"

    def __init__(self, client: HttpClient):
        self.client = client

    def list(self, token: str, validators: Validators) -> ReadResult:
        parts = _split(token)
        if parts is None:
            return read_error(f"{token!r} is not a valid oracle_orc token (host.oraclecloud.com/siteNumber)")
        host, site = parts
        jobs: dict[str, JobRef] = {}
        total = first_total = top = -1
        rows_read = broken = 0
        resp: Response | None = None
        for _ in range(_MAX_PAGES):
            # Later pages carry no validator: a 304 here is not a reading of the board, and none is ever sent.
            got = fetch_list(self.client, _LIST.format(host=host, site=site, offset=rows_read), Validators())
            if isinstance(got, ReadResult):
                return got
            parsed = _page(got)
            if isinstance(parsed, ReadResult):
                return parsed
            resp, (listed, page_total) = got, parsed
            if total > 0 and page_total == 0 and not listed and rows_read >= total - short_allowed(total):
                break  # past the end: Oracle answers every offset past its last row with a count of 0 and no rows
            if total >= 0 and page_total != total and (
                    page_total == 0 or abs(page_total - total) > short_allowed(max(total, page_total))):
                return read_error(f"TotalJobsCount moved from {total} to {page_total} during the read",
                                  status=resp.status)
            total = page_total
            first_total = total if first_total < 0 else first_total
            top = max(top, total)
            if total > _ABSURD:
                return read_error(f"TotalJobsCount {total} is over the {_ABSURD} limit", status=resp.status)
            if total > _MAX_TOTAL:
                return self._newest(host, site, total)
            before = len(jobs)
            for item in listed:
                job = _parse(host, site, item)
                if job is None:
                    broken += 1  # skipped; the read becomes partial
                    continue
                jobs.setdefault(job.native_id, job)
            rows_read += len(listed)
            if len(jobs) + broken >= total:
                break
            if len(jobs) == before and not broken:
                break  # a page brought no new posting: the pages ended or wrapped; the count check below decides
        if resp is None or len(jobs) > top or total - len(jobs) > short_allowed(total):
            return read_error(f"{len(jobs)} distinct postings listed but TotalJobsCount is {total}",
                              status=resp.status if resp else None)
        missing = max(total - len(jobs), 0)
        notes = [f"{len(jobs)} of {total} postings read ({broken} broken, {max(missing - broken, 0)} missing)"
                 ] if missing or broken else []
        if first_total != total or top != total:
            notes.append(f"TotalJobsCount moved from {first_total} to {total} during the read")
        note = "; ".join(notes)
        return finish_list(jobs.values(), resp, validators, partial_note=note)

    def _newest(self, host: str, site: str, total: int) -> ReadResult:
        """The newest `_MAX_TOTAL` postings of a longer list: a partial `ok`, so nothing older is closed. A page that
        fails ends the read there; the first one failing is the read's error."""
        jobs: dict[str, JobRef] = {}
        rows_read, resp = 0, None
        while rows_read < _MAX_TOTAL:
            url = _LIST.format(host=host, site=site, offset=rows_read) + ",sortBy=POSTING_DATES_DESC"
            got = fetch_list(self.client, url, Validators())
            parsed = got if isinstance(got, ReadResult) else _page(got)
            if isinstance(parsed, ReadResult):
                if resp is None:
                    return parsed
                break
            resp, before = got, len(jobs)
            for item in parsed[0]:
                job = _parse(host, site, item)
                if job is not None:
                    jobs.setdefault(job.native_id, job)
            rows_read += len(parsed[0])
            if len(jobs) == before:
                break
        return finish_list(jobs.values(), resp, Validators(),
                           partial_note=f"the newest {len(jobs)} of {total} postings read")

    def head(self, token: str) -> ReadResult:
        """A head read (#251 part 2): one request for the newest postings. A partial `ok` that closes nothing, or
        `unchanged` when it lists none, so it never counts as an empty read."""
        parts = _split(token)
        if parts is None:
            return read_error(f"{token!r} is not a valid oracle_orc token (host.oraclecloud.com/siteNumber)")
        host, site = parts
        got = fetch_list(self.client, _HEAD.format(host=host, site=site), Validators())
        if isinstance(got, ReadResult):
            return got
        parsed = _page(got)
        if isinstance(parsed, ReadResult):
            return parsed
        listed, total = parsed
        jobs: dict[str, JobRef] = {}
        for item in listed:
            job = _parse(host, site, item)
            if job is not None:
                jobs.setdefault(job.native_id, job)
        if not jobs:
            return ReadResult("unchanged", (), Validators(), http_status=got.status, head=True)
        return ReadResult("ok", tuple(jobs.values()), Validators(), http_status=got.status, partial=True,
                          partial_note=f"head read: the newest {len(jobs)} of {total} postings", head=True)

    def body(self, token: str, job: JobRef) -> str | None:
        """The posting's text, or None when it has none. A failed request or a wrong shape raises, so the caller
        counts a failed fetch instead of storing an empty body."""
        parts = _split(token)
        if parts is None or not _SAFE_ID.fullmatch(job.native_id):
            raise ValueError(f"cannot fetch {job.native_id!r} from {token!r}")
        host, site = parts
        resp = self.client.get(_DETAIL.format(host=host, site=site, id=job.native_id))
        if resp.status != 200:
            raise ValueError(f"HTTP {resp.status} for requisition {job.native_id}")
        data = resp.json()
        items = data.get("items") if isinstance(data, dict) else None
        item = items[0] if isinstance(items, list) and items else None
        if not isinstance(item, dict) or not any(key in item for key in _FIELDS):
            raise ValueError(f"requisition {job.native_id} has no external text fields")
        if "Id" in item and _native_id(item["Id"]) != job.native_id:
            raise ValueError(f"the detail answer is for requisition {item['Id']!r}, not {job.native_id}")
        texts = (html_to_text(item[key]) if isinstance(item.get(key), str) else "" for key in _FIELDS)
        return "\n".join(t for t in texts if t) or None
