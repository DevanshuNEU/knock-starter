"""The three once-a-day readers (#7B): Workday tenant sitemaps, company careers site sitemaps and Jobvite list pages.

Each is an `Adapter` (base.py) over its own `DailyClient`, so `ingest.read_board` writes what it lists exactly as it
writes any board read. What they share:

- The list comes from what the site publishes for anyone: the sitemap its robots.txt names (Workday names one per
  site, a careers site one or more), or Jobvite's server-rendered list page. A sitemap lists every open job, so a
  read after days of refusals still sees every posting from the missed days.
- Title and place come from the job's address when that is all there is (`rough`: they never overwrite what a fuller
  read stored). A job page is fetched only for a posting the title and US filters already pass, new postings first,
  then known ones the store still has no text for, at most `pages_per_read` a read and never past the pass's time
  budget. A page gives the real title, place, text and the posting's own date (`datePosted`), so a posting found late
  keeps an honest date. A page that answers 404 or 410 means the job is gone, whatever the sitemap still says.
- A read is whole only when every sitemap file it needed was read; else it is a partial `ok` that closes nothing.
  A sitemap with addresses but no job address the reader recognises is an error, never an empty board, so a change in
  a site's addresses can never close its postings.
"""
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace

from outreach.crawl.ats.workday import _valid_path
from outreach.crawl.base import JobRef, ReadResult, Validators, ids_fingerprint, valid_token
from outreach.crawl.bodies import BODY_LANES
from outreach.crawl.daily.client import DailyClient, Disallowed, Refused, host_of
from outreach.crawl.daily.jobpage import parse_job_page, page_text
from outreach.crawl.daily.sitemap import parse_sitemap
from outreach.net import FetchError
from outreach.rules.config import default_config
from outreach.rules.location import us_status
from outreach.rules.text import clean_text
from outreach.rules.title import classify_title

__all__ = ["Limits", "WorkdaySitemapReader", "CareersSiteReader", "JobviteReader", "workday_job", "careers_job",
           "jobvite_rows"]

_SPACE = re.compile(r"\s+")
_LOCALE = re.compile(r"[a-z]{2}(?:[-_][A-Za-z]{2})?")


@dataclass(frozen=True)
class Limits:
    pages_per_read: int = 40
    sitemap_files_max: int = 25
    jobvite_pages_max: int = 20


def _words(segment: str) -> str:
    text = urllib.parse.unquote(segment).replace("-", " ").replace("_", " ").replace("+", " ")
    return _SPACE.sub(" ", text).strip()


def workday_place(segment: str) -> str:
    """A Workday location segment as text: `McLean-VA` is "McLean, VA", `US-Oregon-Hillsboro` "US Oregon Hillsboro"."""
    words = [w for w in urllib.parse.unquote(segment).split("-") if w]
    if len(words) > 1 and len(words[-1]) == 2 and words[-1].isalpha() and words[-1].isupper():
        return f"{' '.join(words[:-1])}, {words[-1]}"
    return " ".join(words)


def workday_job(url: str, site: str) -> JobRef | None:
    """One Workday sitemap address as a rough job: the native id is the path after the site (the `externalPath` the
    list API gives, so both reads keep one posting), the title the last segment less its `_R123` number, the place
    the segment before it. None for an address that is not one of this site's jobs."""
    segs = [s for s in urllib.parse.urlsplit(url).path.split("/") if s]
    if segs and _LOCALE.fullmatch(segs[0]) and segs[0].casefold() != site.casefold():
        segs = segs[1:]
    if len(segs) < 3 or segs[0].casefold() != site.casefold() or segs[1] != "job":
        return None
    path = "/" + "/".join(segs[1:])
    if not _valid_path(path):
        return None
    last = segs[-1]
    title = _words(last.rsplit("_", 1)[0] if "_" in last else last)
    if not title:
        return None
    place = workday_place(segs[2]) if len(segs) >= 4 else ""
    return JobRef(native_id=path, title=title, url=url, location=place, country=None, posted_on=None, body=None,
                  rough=True)


# A careers site's job address, tried in this order (path only):
_PATTERNS = (
    # Radancy TalentBrew: /job/{place}/{title}/{org}/{id}
    ("talentbrew", re.compile(r"/job/(?P<place>[^/]+)/(?P<title>[^/]+)/(?P<org>\d+)/(?P<id>\d+)/?$", re.I)),
    # SuccessFactors: /{Company}/job/{Place-Title}/{id}/
    ("successfactors", re.compile(r"/job/(?P<title>[^/]+)/(?P<id>\d{5,})/?$", re.I)),
    # Phenom (/{locale}/job/{id}/{title}) and plain sites (/jobs/{id}/{title}/)
    ("id_title", re.compile(r"/jobs?/(?P<id>[A-Za-z0-9_.-]*\d[A-Za-z0-9_.-]*)/(?P<title>[^/]*[A-Za-z][^/]*)/?$",
                            re.I)),
    # An id and nothing else: /jobs/{id}
    ("id_only", re.compile(r"/jobs?/(?P<id>[A-Za-z0-9_.-]*\d[A-Za-z0-9_.-]*)/?$", re.I)),
)


def careers_job(url: str) -> tuple[str, str, str] | None:
    """`(native_id, title, place)` from a careers site job address, or None when it is not one. The title is '' when
    the address carries only an id (Walmart's /us/en/jobs/R-1075582)."""
    path = urllib.parse.urlsplit(url).path
    for _, pattern in _PATTERNS:
        m = pattern.search(path)
        if m:
            parts = m.groupdict()
            return parts["id"], _words(parts.get("title") or ""), _words(parts.get("place") or "")
    return None


def _english(url: str) -> bool:
    return bool(re.search(r"/en(?:[-_][a-z]{2})?(?:/|$)", urllib.parse.urlsplit(url).path, re.I))


_JV_ROW = re.compile(
    r'<td[^>]*class="[^"]*jv-job-list-name[^"]*"[^>]*>\s*<a[^>]*href="/(?P<slug>[^/"]+)/job/(?P<id>[A-Za-z0-9]+)"[^>]*>'
    r"(?P<title>.*?)</a>\s*</td>\s*<td[^>]*class=\"[^\"]*jv-job-list-location[^\"]*\"[^>]*>(?P<place>.*?)</td>",
    re.S | re.I)
_TAGS = re.compile(r"<[^>]+>")


def jobvite_rows(page: str, slug: str) -> list[tuple[str, str, str]]:
    """`(id, title, place)` for each row of a Jobvite list page of `slug` (featured jobs are listed twice; the table
    rows are the list)."""
    import html as _html
    out = []
    for m in _JV_ROW.finditer(page):
        if m.group("slug").lower() != slug.lower():
            continue
        title = _SPACE.sub(" ", _html.unescape(_TAGS.sub(" ", m.group("title")))).strip()
        place = _SPACE.sub(" ", _html.unescape(_TAGS.sub(" ", m.group("place")))).strip()
        if title:
            out.append((m.group("id"), title, place))
    return out


def _error(message: str, status: int | None = None) -> ReadResult:
    return ReadResult("error", (), Validators(), http_status=status, error=message)


class _Reader:
    """What the three readers share: the store facts the pass hands in, the filters and the page fetches."""

    ats = ""

    def __init__(self, client: DailyClient, *, known: Collection[str] = (), needs_detail: Collection[str] = (),
                 limits: Limits = Limits(), rules_cfg=None, should_stop: Callable[[], bool] = lambda: False):
        self.client, self.limits = client, limits
        self.known, self.needs_detail = frozenset(known), frozenset(needs_detail)
        self.rules_cfg = rules_cfg if rules_cfg is not None else default_config()
        self.should_stop = should_stop
        self.pages = 0  # job pages asked for in this read
        self.gone = 0  # pages that said the job is gone
        self.refused: Refused | None = None  # set when a page request stopped the host

    def passes(self, job: JobRef) -> bool:
        """The title and US filters: an engineering or intern title, and a place that is not outside the US."""
        title = clean_text(job.title)
        if classify_title(title, self.rules_cfg).lane not in BODY_LANES:
            return False
        return us_status(clean_text(job.location), job.country, self.rules_cfg, title) != "no"

    def _page(self, job: JobRef) -> JobRef | None | bool:
        """The job as its page gives it; None when the page says it is gone; False when the page told nothing."""
        self.pages += 1
        resp = self.client.get(job.url, kind="page")
        if resp.status in (404, 410):
            self.gone += 1
            return None
        page = parse_job_page(resp.text()) if resp.status == 200 else None
        if page is None:
            return False
        return replace(job, title=page.title, location=page.location or job.location,
                       country=page.country or job.country, posted_on=page.posted_on or job.posted_on,
                       posted_at=page.posted_at or job.posted_at, body=page_text(page) or None, rough=False)

    def details(self, jobs: list[JobRef]) -> list[JobRef]:
        """Fetch the pages of new jobs that pass the filters, then of known ones still lacking text, within the cap
        and the time budget. A refusal stops the fetches (the host is stopped for the day); the list stands."""
        wanted = [j for j in jobs if j.native_id not in self.known and self.passes(j)]
        wanted += [j for j in jobs if j.native_id in self.needs_detail]
        better: dict[str, JobRef | None] = {}
        for job in wanted[:max(0, self.limits.pages_per_read)]:
            if self.should_stop():
                break
            try:
                got = self._page(job)
            except Refused as e:
                self.refused = e
                break
            except (Disallowed, FetchError):
                continue
            if got is not False:
                better[job.native_id] = got
        out = []
        for job in jobs:
            if job.native_id in better:
                if better[job.native_id] is not None:
                    out.append(better[job.native_id])
            else:
                out.append(job)
        return out

    def finish(self, jobs: list[JobRef], validators: Validators, notes: list[str]) -> ReadResult:
        """The read's result: unchanged when the ids are the ones the board had and nothing needs a page, else ok
        (partial with the notes)."""
        unique = list({j.native_id: j for j in reversed(jobs)}.values())[::-1]
        if not unique:
            return ReadResult("empty", (), Validators()) if not notes else _error("; ".join(notes))
        fingerprint = ids_fingerprint(j.native_id for j in unique)
        whole = not notes
        if whole and fingerprint == validators.ids_fingerprint and not self.needs_detail:
            return ReadResult("unchanged", (), validators)
        detailed = self.details(unique)
        if not detailed:
            return _error("every listed job page answered that the job is gone")
        if self.gone:
            fingerprint = ids_fingerprint(j.native_id for j in detailed)
        if not whole:
            return ReadResult("ok", tuple(detailed), Validators(), partial=True, partial_note="; ".join(notes))
        return ReadResult("ok", tuple(detailed), Validators(ids_fingerprint=fingerprint))

    def body(self, token: str, job: JobRef) -> str | None:
        """The posting text from its page (the Adapter contract; the pass fetches pages in `list` instead)."""
        got = self._page(job)
        return got.body if isinstance(got, JobRef) else None

    def _sitemap_jobs(self, first: list[str], host: str, parse: Callable[[str], JobRef | None]
                      ) -> tuple[list[JobRef], list[str], int]:
        """Read the sitemap files breadth first (an index names more), at most `sitemap_files_max`, only on `host` or a
        host its own sitemap forwards to (Paramount and Volkswagen moved their careers sites so, 2026-12-26).
        Returns the jobs, the notes of what could not be read and how many addresses were listed in all."""
        queue, seen, jobs, notes = list(dict.fromkeys(first)), set(), [], []
        listed = files = 0
        hosts = {host}
        while queue:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            if files >= self.limits.sitemap_files_max:
                notes.append(f"more than {self.limits.sitemap_files_max} sitemap files; the rest were not read")
                break
            files += 1
            try:
                resp = self.client.get(url, kind="sitemap")
            except Disallowed as e:
                notes.append(str(e))
                continue
            except FetchError as e:
                notes.append(f"{url}: {e}")
                continue
            if resp.status != 200:
                notes.append(f"HTTP {resp.status} from {url}")
                continue
            hosts.add(host_of(resp.url) or host)
            try:
                found = parse_sitemap(resp.body)
            except ValueError as e:
                notes.append(f"{url}: {e}")
                continue
            if found.index:
                queue += [e.loc for e in found.entries if host_of(e.loc) in hosts]
                continue
            listed += len(found.entries)
            for entry in found.entries:
                if host_of(entry.loc) not in hosts:
                    continue
                job = parse(entry.loc)
                if job is not None:
                    jobs.append(job)
        return jobs, notes, listed


class WorkdaySitemapReader(_Reader):
    """A Workday site through the sitemap its tenant's robots.txt names: `/{site}/siteMap.xml`."""

    ats = "workday"

    def list(self, token: str, validators: Validators) -> ReadResult:
        if not valid_token("workday", token):
            return _error(f"{token!r} is not a valid workday token")
        tenant_dc, site = token.split("/")
        host = f"{tenant_dc.split('.')[0]}.{tenant_dc.split('.')[1]}.myworkdayjobs.com"
        try:
            robots = self.client.robots(host)
            named = [u for u in robots.sitemaps if host_of(u) == host and _site_of(u).casefold() == site.casefold()]
            maps = named or [f"https://{host}/{site}/siteMap.xml"]
            jobs, notes, listed = self._sitemap_jobs(maps, host, lambda url: workday_job(url, site))
        except Refused as e:
            return _error(f"stopped for the day: {e.why}", _status(e.why))
        if listed == 0 and notes:
            return _error("; ".join(notes))
        if listed and not jobs:
            return _error(f"none of the {listed} sitemap addresses is a job of site {site}")
        return self.finish(jobs, validators, notes)


def _site_of(url: str) -> str:
    segs = [s for s in urllib.parse.urlsplit(url).path.split("/") if s]
    if segs and _LOCALE.fullmatch(segs[0]) and len(segs) > 2:
        segs = segs[1:]
    return segs[0] if segs else ""


def _status(why: str) -> int | None:
    m = re.match(r"HTTP (\d{3})", why)
    return int(m.group(1)) if m else None


class CareersSiteReader(_Reader):
    """A company careers site (Phenom, Radancy TalentBrew, SuccessFactors or the company's own) through the sitemap
    its robots.txt names, else `/sitemap.xml`. The token is the site's host."""

    ats = "careers_site"

    def list(self, token: str, validators: Validators) -> ReadResult:
        if not valid_token("careers_site", token):
            return _error(f"{token!r} is not a valid careers site host")
        host = token
        try:
            robots = self.client.robots(host)
            maps = [u for u in robots.sitemaps if host_of(u) == host] or [f"https://{host}/sitemap.xml"]
            jobs, notes, listed = self._sitemap_jobs(maps, host, self._job)
        except Refused as e:
            return _error(f"stopped for the day: {e.why}", _status(e.why))
        if listed == 0 and notes:
            return _error("; ".join(notes))
        titled = [j for j in jobs if j.title]
        untitled = len(jobs) - len(titled)
        if listed and not jobs:
            return _error(f"none of the {listed} sitemap addresses is a job address this reader knows")
        if jobs and not titled:
            return _error(f"the sitemap lists {untitled} jobs by number only, with no title to filter by; reading "
                          "them would mean opening every job page")
        # A job listed by number only (no title in its address) is kept when Knock already has it, so a whole read
        # does not close it; a new one has no title to pass the filters with and waits.
        kept = [j for j in jobs if j.title or j.native_id in self.known]
        best: dict[str, JobRef] = {}
        for job in kept:  # one posting per id: the English address when a site lists one job in several languages
            if job.native_id not in best or (_english(job.url) and not _english(best[job.native_id].url)):
                best[job.native_id] = job
        return self.finish(list(best.values()), validators, notes)

    def _job(self, url: str) -> JobRef | None:
        found = careers_job(url)
        if found is None:
            return None
        native_id, title, place = found
        return JobRef(native_id=native_id, title=title, url=url, location=place, country=None, posted_on=None,
                      body=None, rough=True)


class JobviteReader(_Reader):
    """A Jobvite company through its server-rendered list page, `jobs.jobvite.com/{company}/jobs`, page by page."""

    ats = "jobvite"
    HOST = "jobs.jobvite.com"

    def list(self, token: str, validators: Validators) -> ReadResult:
        if not valid_token("jobvite", token):
            return _error(f"{token!r} is not a valid jobvite token")
        base = f"https://{self.HOST}/{token}/jobs"
        jobs: list[JobRef] = []
        notes: list[str] = []
        try:
            page_no, url = 0, base
            while url:
                resp = self.client.get(url, kind="list")
                if resp.status != 200:
                    if page_no == 0:
                        return _error(f"HTTP {resp.status} from {url}", resp.status)
                    notes.append(f"HTTP {resp.status} from {url}")
                    break
                text = resp.text()
                rows = jobvite_rows(text, token)
                if page_no == 0 and not rows:
                    return _error(f"no job rows on {url}: not a Jobvite list page, or its markup changed")
                before = len(jobs)
                jobs += [JobRef(native_id=i, title=t, url=f"https://{self.HOST}/{token}/job/{i}", location=p,
                                country=None, posted_on=None, body=None) for i, t, p in rows]
                page_no += 1
                nxt = f"?p={page_no}"
                url = f"{base}{nxt}" if (f'/{token}/jobs{nxt}"' in text and len(jobs) > before) else ""
                if url and page_no >= self.limits.jobvite_pages_max:
                    notes.append(f"more than {self.limits.jobvite_pages_max} list pages; the rest were not read")
                    break
        except Refused as e:
            if not jobs:
                return _error(f"stopped for the day: {e.why}", _status(e.why))
            notes.append(f"stopped for the day: {e.why}")
        except (Disallowed, FetchError) as e:
            if not jobs:
                return _error(str(e))
            notes.append(str(e))
        return self.finish(jobs, validators, notes)
