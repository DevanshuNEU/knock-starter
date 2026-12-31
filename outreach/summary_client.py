"""Reads Knock's summary from the running API (docs/api-summary.md, schema 1) for the MCP tool `knock_status`.

One GET over HTTP, standard library only, so the MCP process gets Knock's numbers without importing the API or the
sender (tests/test_mcp_boundary.py, tests/test_mcp_limits.py). It lives outside `outreach/mcp` because no file
there may use a network module; this is the one read it makes. The address comes from
`outreach.plan.config.summary_url`, which takes only the summary route on 127.0.0.1. No body, no proxy, no
redirect followed. It never raises: a failure comes back as a plain sentence.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

__all__ = ["SUMMARY_SCHEMA", "read_summary"]

SUMMARY_SCHEMA = 1
MAX_BYTES = 1_000_000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an error here: the read goes to the configured address and nowhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_summary(url: str, timeout: float) -> tuple[dict | None, str | None]:
    """(the summary as the API sent it, None), or (None, why in plain words)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as err:
        err.close()
        return None, f"Knock's API answered the summary with an error (HTTP {err.code}), so its numbers are not here."
    except (urllib.error.URLError, OSError) as err:
        if isinstance(err, TimeoutError) or isinstance(getattr(err, "reason", None), TimeoutError):
            return None, (f"Knock's API did not answer the summary within {timeout:g} seconds, so its numbers are "
                          "not here.")
        return None, "Knock's API is not answering (is the API job running?), so its numbers are not here."
    if len(raw) > MAX_BYTES:
        return None, "Knock's summary was far larger than expected, so it was not read."
    try:
        body = json.loads(raw)
    except ValueError:
        return None, "Knock's summary was not readable JSON, so its numbers are not here."
    schema = body.get("schema") if isinstance(body, dict) else None
    if type(schema) is not int or schema != SUMMARY_SCHEMA:
        return None, (f"Knock's summary has schema {schema!r}, and this server reads schema {SUMMARY_SCHEMA} only, "
                      "so its numbers are not here. Update this checkout.")
    return body, None
