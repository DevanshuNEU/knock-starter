"""The one HTTP layer: every stream's requests go through here (standard library only; #31 and #21 import it).

Transport failures raise FetchError. Any HTTP status, 404 and 503 included, comes back as a Response, because what a
status means is the caller's call. The default profile declares itself with USER_AGENT and sends nothing else that
identifies anyone: no email address, no contact URL, no name.

No request reaches this Mac or a private network (#9 audit fixes ruling, 2026-12-29): a page can name or redirect to any
address, and a service here may act on a plain GET. The check is made where the connection opens (`connect_public`), on
the addresses the name resolved to, so it holds for every redirect and for a public name that points inside.
"""
from __future__ import annotations

import http.client
import http.cookiejar
import ipaddress
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

__all__ = ["USER_AGENT", "Response", "FetchError", "HttpClient", "UrllibClient", "SpacedClient", "connect_public"]

USER_AGENT = "outreach-crawler/1.0 (personal job search)"

# The Chrome header set from recon/lca/dl.sh: the DOL site answers 403 to a bare client. No Accept-Encoding, because
# urllib does not decompress and the server would send a compressed body we could not read.
_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/129.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "sec-ch-ua": '"Chromium";v="129", "Not=A?Brand";v="8"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"macOS"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Upgrade-Insecure-Requests": "1",
}
_DECLARED_HEADERS = {"User-Agent": USER_AGENT}
_PROFILES = {"declared": _DECLARED_HEADERS, "browser": _BROWSER_HEADERS}
_REDIRECTS = (301, 302, 303, 307, 308)
_CHUNK = 64 * 1024


@dataclass(frozen=True)
class Response:
    status: int
    url: str
    body: bytes
    headers: Mapping[str, str]  # keys lower case

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> object:
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ValueError(f"not JSON: {e}") from e


class FetchError(Exception):
    """The request did not produce an HTTP response: a network failure, a timeout, or a body over the size cap."""

    def __init__(self, kind: Literal["network", "timeout", "too_large"], message: str = ""):
        super().__init__(f"{kind}: {message}" if message else kind)
        self.kind = kind


class HttpClient(Protocol):
    def get(self, url: str, headers: Mapping[str, str] | None = None, *, follow_redirects: bool = False,
            max_bytes: int | None = None) -> Response:
        """`max_bytes` caps this response only; None keeps the client's own cap."""
        ...

    def post(self, url: str, body: bytes, headers: Mapping[str, str] | None = None) -> Response:
        ...

    def download(self, url: str, dest: Path, headers: Mapping[str, str] | None = None) -> int:
        """Stream to `dest.part`, then rename. A failure leaves no `dest`. Returns the bytes written."""
        ...


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _public(address: str) -> bool:
    """Whether an address is on the public internet. An IPv6 address that carries an IPv4 one (mapped, NAT64, 6to4) is
    judged by the one it carries."""
    ip = ipaddress.ip_address(address.partition("%")[0])
    if ip.version == 6:
        carried = ip.ipv4_mapped or ip.sixtofour
        if carried is None and ip in _NAT64:
            carried = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        ip = carried or ip
    return ip.is_global and not ip.is_multicast


def connect_public(address: tuple[str, int], timeout=None, source_address=None) -> socket.socket:
    """`socket.create_connection` to a public address only. The name is resolved once and the connection goes to an
    address that was checked, so a name that answers differently the next time gains nothing. FetchError when it has no
    public address."""
    host, port = address
    found = [info[4][0] for info in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)]
    public = [ip for ip in dict.fromkeys(found) if _public(ip)]
    if not public:
        raise FetchError("network", f"{host} is a private or local address, so it is not asked")
    for left in range(len(public) - 1, -1, -1):
        try:
            return socket.create_connection((public[len(public) - 1 - left], port), timeout, source_address)
        except OSError:
            if left == 0:
                raise
    raise AssertionError("unreachable: the last address returns or raises")


def _through(connection: type) -> Callable:
    """A connection of this class that opens through `connect_public`."""
    def build(*args, **kwargs):
        conn = connection(*args, **kwargs)
        conn._create_connection = connect_public
        return conn
    return build


class _PublicHTTP(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_through(http.client.HTTPConnection), req)


class _PublicHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_through(http.client.HTTPSConnection), req, context=self._context)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _host(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def _is_timeout(e: BaseException) -> bool:
    return isinstance(e, (socket.timeout, TimeoutError)) or (
        isinstance(e, urllib.error.URLError) and isinstance(e.reason, (socket.timeout, TimeoutError)))


class UrllibClient:
    """The real client. `declared` sends USER_AGENT only; `browser` sends Chrome's header set and keeps cookies.

    A caller's explicit header, a User-Agent included, replaces the profile's value of the same name (case blind).
    When a followed redirect changes host, the caller's headers other than User-Agent are not sent on to it.
    A private or local address is refused (`connect_public`), and no proxy is used, since a proxy would do the resolving.
    `private_ok` lifts both, for tests that serve on this machine.
    """

    def __init__(self, profile: Literal["declared", "browser"] = "declared", timeout_s: float = 30.0,
                 max_bytes: int = 20_000_000, max_redirects: int = 3, *, private_ok: bool = False):
        if profile not in _PROFILES:
            raise ValueError(f"profile {profile!r} is not one of {sorted(_PROFILES)}")
        self.profile = profile
        self.timeout_s = timeout_s
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        handlers: list = [_NoRedirect()]
        if not private_ok:
            handlers += [urllib.request.ProxyHandler({}), _PublicHTTP(), _PublicHTTPS()]
        self._jar: http.cookiejar.CookieJar | None = None
        if profile == "browser":
            self._jar = http.cookiejar.CookieJar()
            handlers.append(urllib.request.HTTPCookieProcessor(self._jar))
        self._opener = urllib.request.build_opener(*handlers)
        self._opener.addheaders = []  # no urllib default User-Agent: the profile decides

    def _request(self, url: str, headers: Mapping[str, str] | None) -> urllib.request.Request:
        merged = {k.lower(): (k, v) for k, v in _PROFILES[self.profile].items()}
        for k, v in (headers or {}).items():
            merged[k.lower()] = (k, v)
        if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            raise FetchError("network", f"{url!r} is not an http or https URL")
        try:
            return urllib.request.Request(url, headers=dict(merged.values()))
        except ValueError as e:
            raise FetchError("network", f"{url!r}: {e}") from e

    def _open(self, req: urllib.request.Request):
        """Send one request without following redirects; return (status, url, headers, stream)."""
        try:
            try:
                resp = self._opener.open(req, timeout=self.timeout_s)
            except urllib.error.HTTPError as e:
                resp = e  # an HTTP status is an answer, not a failure
            return resp
        except FetchError:
            raise
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise FetchError("timeout" if _is_timeout(e) else "network", f"{req.full_url}: {e}") from e

    def _read(self, resp, cap: int | None = None) -> bytes:
        cap = self.max_bytes if cap is None else cap
        declared = resp.headers.get("Content-Length")
        if declared and declared.isdigit() and int(declared) > cap:
            raise FetchError("too_large", f"{declared} bytes over {cap}")
        try:
            data = resp.read(cap + 1)
        except (OSError, http.client.HTTPException) as e:
            raise FetchError("timeout" if _is_timeout(e) else "network", str(e)) from e
        if len(data) > cap:
            raise FetchError("too_large", f"over {cap} bytes")
        return data

    @staticmethod
    def _headers(resp) -> dict[str, str]:
        """Header names lower case; a repeated header keeps its last value, except `set-cookie`, whose values are
        joined one per line (each answer may set several cookies, and an Expires date holds a comma)."""
        out: dict[str, str] = {}
        for k, v in resp.headers.items():
            k = k.lower()
            out[k] = f"{out[k]}\n{v}" if k == "set-cookie" and k in out else v
        return out

    def _send(self, req: urllib.request.Request, follow: bool, headers: Mapping[str, str] | None = None):
        """Open, following up to max_redirects GET redirects when asked. Returns the open response."""
        hops = 0
        while True:
            resp = self._open(req)
            status = resp.status if hasattr(resp, "status") else resp.getcode()
            location = resp.headers.get("Location")
            if not (follow and status in _REDIRECTS and location and hops < self.max_redirects):
                return resp
            resp.close()
            hops += 1
            target = urllib.parse.urljoin(req.full_url, location)
            if _host(target) != _host(req.full_url):
                # Do not hand any caller header to another host: a token, a cookie, or a User-Agent that carries a
                # contact address (SEC's does). The profile's own User-Agent applies from here.
                headers = {}
            req = self._request(target, headers)

    def _do(self, req, follow: bool, headers=None, cap: int | None = None) -> Response:
        resp = self._send(req, follow, headers)
        try:
            status = resp.status if hasattr(resp, "status") else resp.getcode()
            return Response(status, resp.geturl() if hasattr(resp, "geturl") else req.full_url, self._read(resp, cap),
                            self._headers(resp))
        finally:
            resp.close()

    def get(self, url: str, headers: Mapping[str, str] | None = None, *, follow_redirects: bool = False,
            max_bytes: int | None = None) -> Response:
        return self._do(self._request(url, headers), follow_redirects, headers, max_bytes)

    def post(self, url: str, body: bytes, headers: Mapping[str, str] | None = None) -> Response:
        req = self._request(url, headers)
        req.data = body
        req.method = "POST"
        return self._do(req, False)

    def download(self, url: str, dest: Path, headers: Mapping[str, str] | None = None) -> int:
        dest = Path(dest)
        part = dest.with_name(dest.name + ".part")
        resp = self._send(self._request(url, headers), True, headers)
        try:
            status = resp.status if hasattr(resp, "status") else resp.getcode()
            if not 200 <= status < 300:
                raise FetchError("network", f"{url}: HTTP {status}")
            declared = resp.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > self.max_bytes:
                raise FetchError("too_large", f"{declared} bytes over {self.max_bytes}")
            total = 0
            try:
                with open(part, "wb") as f:
                    while True:
                        try:
                            chunk = resp.read(_CHUNK)
                        except (OSError, http.client.HTTPException) as e:
                            raise FetchError("timeout" if _is_timeout(e) else "network", str(e)) from e
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > self.max_bytes:
                            raise FetchError("too_large", f"over {self.max_bytes} bytes")
                        f.write(chunk)
                os.replace(part, dest)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
            return total
        finally:
            resp.close()


# data.sec.gov and www.sec.gov get a short interval: 0.15 s keeps SEC under 10 requests a second.
_DEFAULT_PER_HOST = {"data.sec.gov": 0.15, "www.sec.gov": 0.15}


class SpacedClient:
    """Waits so two requests to one host start at least the interval apart.

    `per_host` maps a host (any case) to its own interval and is merged over the SEC defaults, so a caller's entries
    never loosen `data.sec.gov` or `www.sec.gov` unless it names them. Hosts not named use `min_interval_s`.
    """

    def __init__(self, inner: HttpClient, *, min_interval_s: float = 1.5, per_host: dict[str, float] | None = None,
                 clock=time.monotonic, sleep=time.sleep):
        self.inner = inner
        self.min_interval_s = min_interval_s
        self.per_host = {**_DEFAULT_PER_HOST, **{h.lower(): v for h, v in (per_host or {}).items()}}
        self._clock = clock
        self._sleep = sleep
        self._next_start: dict[str, float] = {}

    def _wait(self, url: str) -> None:
        host = _host(url)
        interval = self.per_host.get(host, self.min_interval_s)
        now = self._clock()
        due = self._next_start.get(host, now)
        wait = max(0.0, due - now)
        if wait:
            self._sleep(wait)
        self._next_start[host] = max(now, due) + interval

    def get(self, url: str, headers: Mapping[str, str] | None = None, *, follow_redirects: bool = False,
            max_bytes: int | None = None) -> Response:
        self._wait(url)
        extra = {} if max_bytes is None else {"max_bytes": max_bytes}
        return self.inner.get(url, headers, follow_redirects=follow_redirects, **extra)

    def post(self, url: str, body: bytes, headers: Mapping[str, str] | None = None) -> Response:
        self._wait(url)
        return self.inner.post(url, body, headers)

    def download(self, url: str, dest: Path, headers: Mapping[str, str] | None = None) -> int:
        self._wait(url)
        return self.inner.download(url, dest, headers)
