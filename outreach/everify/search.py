"""The public E-Verify Employer Search, asked the way its own page asks it (job plan step 7, his ruling of Dec 21).

https://www.e-verify.gov/e-verify-employer-search embeds a Tableau dashboard served from `HOST`. It has no download, so a
lookup is one name search, sent as the dashboard's own page sends it: open a viewing session (the page load, four
requests: the view, start session, bootstrap, and the "enrolled in the last 30 years" date filter the page's own
filter offers), then one request per name (the Business Name box, a case blind substring match over the legal name
and the DBA). The answer is the dashboard's Employer List.

The politeness rules are code here, whatever a caller asks:

- the declared User-Agent (`outreach.net.USER_AGENT`) and no browser headers; no cookies are kept, no script is run,
  no headless browser is used;
- `HOST`'s robots.txt is read first; a path it disallows is never sent (`Disallowed`);
- at least `REQUEST_GAP_S` between any two requests (e-verify.gov's own robots.txt asks for a 10 second crawl delay);
- the first 429, 403, challenge page, server error or no answer raises `Refused`: the caller stops for the day and
  nothing more is sent from this object.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import uuid
from collections.abc import Callable

from outreach.crawl.daily.client import refusal
from outreach.crawl.daily.robots import from_answer
from outreach.net import USER_AGENT, FetchError, HttpClient, Response

__all__ = ["HOST", "PAGE", "REQUEST_GAP_S", "TOO_MANY", "Refused", "Disallowed", "Search", "parse_chunks",
           "extract_rows"]

HOST = "bigdataanalyticspub-sb.uscis.dhs.gov"
PAGE = "https://www.e-verify.gov/e-verify-employer-search"  # the public page he opens, and the source of a fact
REQUEST_GAP_S = 10.0
TOO_MANY = "too_many"  # more records than the dashboard sends as data (it draws them as an image instead)

_BASE = f"https://{HOST}"
_WB = "E-VerifyEmployerSearch_17259895596010"
_VIEW = "Dashboard"
_DS = "[sqlproxy.15qemdk1e00bon1cka77w1yx90d2]"
_FN_NAME = _DS + ".[none:Calculation_463589342390259718:nk]"
_FN_DATE = _DS + ".[none:Date_Enrolled:qk]"
_FILTER_WS = "Total Records Filtered"
_LIST_WS = "Employer List"
_UA = {"User-Agent": USER_AGENT}


class Refused(Exception):
    """The search refused Knock or did not answer. Nothing more is sent today."""

    def __init__(self, why: str):
        super().__init__(f"the E-Verify search stopped for the day: {why}")
        self.why = why


class Disallowed(Refused):
    """robots.txt does not let Knock ask, so nothing was sent."""


class Search:
    """One viewing session, opened on the first `find`. Not thread safe; one lookup at a time."""

    def __init__(self, http: HttpClient, *, gap_s: float = REQUEST_GAP_S, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.http, self.gap_s, self._clock, self._sleep = http, gap_s, clock, sleep
        self._next = 0.0
        self._stopped: str | None = None
        self._sid: str | None = None
        self._root = ""
        self._segs: dict[int, dict] = {}
        self._last: list[dict] | str = TOO_MANY  # the unfiltered list is the whole database
        self._rules = None  # robots.txt, read once
        self.requests = 0

    # ---- the one request path ------------------------------------------------------------------------------------

    def _send(self, method: str, url: str, body: bytes = b"", headers: dict | None = None,
              check_robots: bool = True) -> Response:
        if self._stopped:
            raise Refused(self._stopped)
        if check_robots:
            self._robots(url)
        now = self._clock()
        if now < self._next:
            self._sleep(self._next - now)
        self._next = max(now, self._next) + self.gap_s
        self.requests += 1
        merged = {**(headers or {}), **_UA}
        try:
            resp = self.http.get(url, merged) if method == "GET" else self.http.post(url, body, merged)
        except FetchError as e:
            raise self._stop(f"no answer ({e.kind})") from e
        why = refusal(resp)
        if why is None and not (200 <= resp.status < 300) and check_robots:
            why = f"HTTP {resp.status}"
        if why:
            raise self._stop(why)
        return resp

    def _stop(self, why: str) -> Refused:
        self._stopped = why
        return Refused(why)

    def _robots(self, url: str) -> None:
        if self._rules is None:
            resp = self._send("GET", f"{_BASE}/robots.txt", check_robots=False)
            self._rules = from_answer(resp.status, resp.text() if resp.status == 200 else "")
        if not self._rules.allows(url):
            why = f"robots.txt on {HOST} does not allow {urllib.parse.urlsplit(url).path}"
            self._stopped = why
            raise Disallowed(why)

    # ---- the session -----------------------------------------------------------------------------------------------

    def _start(self) -> None:
        view = f"{_BASE}/views/{_WB}/{_VIEW}?:embed=y&:showVizHome=no"
        self._send("GET", view)
        r = self._send("POST", f"{_BASE}/vizql/w/{_WB}/v/{_VIEW}/startSession/viewing?:embed=y&:showVizHome=no",
                       headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded",
                                "Tableau-Viz-Location": view, "Tableau-Viz-Path": f"/w/{_WB}#1"})
        cfg = _json(r)
        if not all(isinstance(cfg.get(k), str) for k in ("sessionid", "vizql_root", "showParams")):
            raise self._stop("the dashboard answered in a form Knock cannot read")
        self._sid, self._root = cfg["sessionid"], _BASE + cfg["vizql_root"]
        size = json.dumps({"w": 925, "h": 1695})
        form = {
            "sheet_id": _VIEW, "worksheetPortSize": size, "dashboardPortSize": size, "clientDimension": size,
            "renderMapsClientSide": "true", "isBrowserRendering": "true", "browserRenderingThreshold": "3000",
            "formatDataValueLocally": "false", "navType": "Reload", "navSrc": "Top", "devicePixelRatio": "2",
            "clientRenderPixelLimit": "25000000", "sheetName": _VIEW, "showParams": cfg["showParams"],
            "stickySessionKey": "", "filterTileSize": "200", "locale": "en_US", "language": "en",
            "verboseMode": "false", ":session_feature_flags": "{}", "keychain_version": "1",
        }
        r = self._send("POST", f"{self._root}/bootstrapSession/sessions/{urllib.parse.quote(self._sid)}",
                       urllib.parse.urlencode(form).encode(),
                       {"Accept": "text/javascript", "Content-Type": "application/x-www-form-urlencoded",
                        "X-Tsi-Active-Tab": _VIEW})
        try:
            merge_segments(self._segs, parse_chunks(r.text()))
        except (ValueError, KeyError) as e:
            raise self._stop("the dashboard answered in a form Knock cannot read") from e
        self._command("relative-date-filter", {
            "worksheet": _FILTER_WS, "dashboard": _VIEW, "globalFieldName": _FN_DATE,
            "datePeriodType": "year", "dateRangeType": "lastn", "rangeN": "30"})

    def _command(self, name: str, params: dict[str, str]) -> object:
        url = f"{self._root}/sessions/{urllib.parse.quote(self._sid or '')}/commands/tabdoc/{name}"
        body, ctype = _multipart(params)
        r = self._send("POST", url, body, {"Accept": "text/javascript", "Content-Type": ctype,
                                           "X-Tsi-Active-Tab": _VIEW})
        res = _json(r)
        merge_segments(self._segs, res)
        return res

    def find(self, name: str) -> list[dict] | str:
        """The Employer List rows for `name` (each a dict of the dashboard's columns), or `TOO_MANY`."""
        if self._sid is None:
            self._start()
        res = self._command("categorical-quick-filter-pattern", {
            "worksheet": _FILTER_WS, "dashboard": _VIEW, "patternFilterString": name, "fn": _FN_NAME,
            "membershipTarget": "filter"})
        try:
            rows = extract_rows(res, self._segs)
        except (KeyError, IndexError, TypeError, AttributeError, ValueError) as e:
            raise self._stop("the dashboard answered in a form Knock cannot read") from e
        if rows is None:  # the dashboard leaves the list out when the filter did not change it
            rows = self._last
        self._last = rows
        return rows


def _json(resp: Response) -> dict:
    try:
        out = resp.json()
    except ValueError as e:
        raise Refused("the dashboard answered in a form Knock cannot read") from e
    if not isinstance(out, dict):
        raise Refused("the dashboard answered in a form Knock cannot read")
    return out


def _multipart(params: dict[str, str]) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in params.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


# ---- reading Tableau's answer ----------------------------------------------------------------------------------------

def parse_chunks(text: str) -> list:
    """The bootstrap answer: `<length>;<json>` pieces, one after another."""
    out, i = [], 0
    while i < len(text):
        j = text.index(";", i)
        n = int(text[i:j])
        out.append(json.loads(text[j + 1: j + 1 + n]))
        i = j + 1 + n
    return out


def _find(o, key):
    if isinstance(o, dict):
        if key in o:
            yield o[key]
        for v in o.values():
            yield from _find(v, key)
    elif isinstance(o, list):
        for v in o:
            yield from _find(v, key)


def merge_segments(segs: dict[int, dict], res) -> None:
    """Tableau sends its value dictionary a piece at a time; an index addresses every piece seen in the session."""
    for dd in _find(res, "dataDictionary"):
        if isinstance(dd, dict):
            for k, seg in (dd.get("dataSegments") or {}).items():
                if isinstance(seg, dict):  # a null segment adds nothing
                    segs[int(k)] = seg


def _pools(segs: dict[int, dict]) -> dict[str, list]:
    out: dict[str, list] = {}
    for k in sorted(segs):
        for col in segs[k].get("dataColumns", []):
            out.setdefault(col["dataType"], []).extend(col["dataValues"])
    return out


def _visual(res, sheet: str):
    for z in _find(res, "zones"):
        if isinstance(z, dict):
            for v in z.values():
                if isinstance(v, dict) and v.get("worksheet") == sheet:
                    vis = v.get("presModelHolder", {}).get("visual")
                    if vis:
                        return vis
    return None


def extract_rows(res, segs: dict[int, dict]) -> list[dict] | str | None:
    """The Employer List's rows; `TOO_MANY` when it came as an image; None when the answer left the list out.
    An index of 0 or more points into the column's own type; a negative one, -i, into the strings at i - 1."""
    vis = _visual(res, _LIST_WS)
    if not vis:
        return None
    if "vizData" not in vis:
        return TOO_MANY
    pools = _pools(segs)
    cols = vis["vizData"]["paneColumnsData"]
    out: dict[str, list] = {}
    for ci, vc in enumerate(cols["vizDataColumns"]):
        cap = vc.get("fieldCaption")
        if not vc.get("fn") or not cap:
            continue
        for pane in cols["paneColumnsList"]:
            pc = pane["vizPaneColumns"][ci]
            vals = []
            for k in pc.get("aliasIndices") or pc.get("valueIndices") or []:
                pool = pools.get("cstring", []) if k < 0 else pools.get(vc.get("dataType"), [])
                j = -k - 1 if k < 0 else k
                vals.append(pool[j] if j < len(pool) else None)
            if vals:
                out[cap] = vals
    n = max((len(v) for v in out.values()), default=0)
    return [{c: (v[i] if i < len(v) else None) for c, v in out.items()} for i in range(n)]
