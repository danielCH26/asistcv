"""
Availability check for offer links.

An offer is only useful if the link actually takes the candidate to the
vacancy. QA on production (2026-12-15) showed the opposite: **0 of 24**
links stored in the last two days led to a live job posting.

* LinkedIn and Indeed answer anonymous clients with a bot wall
  (429/403) or bounce to their homepage, so the candidate ends up on
  ``linkedin.com/jobs/`` instead of on the vacancy.
* Lever and Greenhouse answer ``404`` when the posting has been closed:
  the vacancy was already gone by the time the alert went out.

So the rule is simple: **before an offer is stored, its link has to prove
it is open**. The check is a plain HTTP request (no credits involved),
and the link that gets stored is the final one after redirects.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

# A browser user-agent: some boards answer differently to obvious bots.
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

#: The posting is closed: the board says so in the body.
_CLOSED_RE = re.compile(
    r"sorry, we couldn't find anything|the job posting you're looking for might have closed|"
    r"no longer accepting|this (?:job|position|vacancy) (?:is|has been) (?:closed|removed|filled)|"
    r"position (?:has been )?(?:closed|filled)|we can't find that page",
    re.IGNORECASE,
)

#: The page sends the visitor back to the homepage instead of the vacancy.
#: LinkedIn answers anonymous clients this way, and the candidate ends up on
#: ``linkedin.com/jobs/`` — exactly the "not a real offer" complaint.
_REFRESH_RE = re.compile(
    r"<meta[^>]+http-equiv=[\"']?refresh[\"']?[^>]*content=[\"']?\s*\d+\s*;\s*url=([^\"'>]+)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LinkCheck:
    """Outcome of checking one offer link."""

    ok: bool
    final_url: str
    status: int | None = None
    reason: str = ""


def _redirects_to_homepage(body: str, original_host: str) -> bool:
    """True if the page bounces the visitor to its own homepage."""
    match = _REFRESH_RE.search(body or "")
    if not match:
        return False
    target = match.group(1).strip().strip("'\"")
    parsed = urlparse(target)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host and host != original_host:
        # Redirects to another site — not the homepage bounce we look for.
        return False
    path = (parsed.path or "/").rstrip("/")
    return path == ""


async def verify_offer_link(
    url: str,
    *,
    timeout: float = 15.0,
    client: httpx.AsyncClient | None = None,
) -> LinkCheck:
    """Check that ``url`` opens a live vacancy.

    Returns a :class:`LinkCheck` whose ``final_url`` is the URL after
    redirects — that is the one worth storing and sending.
    """
    if not url or not url.lower().startswith(("http://", "https://")):
        return LinkCheck(ok=False, final_url=url or "", reason="url invalida")

    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]

    async def _do(client_: httpx.AsyncClient) -> LinkCheck:
        try:
            response = await client_.get(url, follow_redirects=True)
        except Exception as exc:  # noqa: BLE001 — the check never raises
            return LinkCheck(
                ok=False, final_url=url, reason=f"no verificable ({type(exc).__name__})"
            )

        body = response.text or ""
        final = urlparse(str(response.url))
        final_host = final.netloc.lower()
        if final_host.startswith("www."):
            final_host = final_host[4:]

        if response.status_code != 200:
            return LinkCheck(
                ok=False,
                final_url=str(response.url),
                status=response.status_code,
                reason=f"HTTP {response.status_code}",
            )
        if _CLOSED_RE.search(body):
            return LinkCheck(
                ok=False, final_url=str(response.url), status=200, reason="posicion cerrada"
            )
        if _redirects_to_homepage(body, final_host):
            return LinkCheck(
                ok=False,
                final_url=str(response.url),
                status=200,
                reason="redirige a la pagina de inicio",
            )
        return LinkCheck(ok=True, final_url=str(response.url), status=200)

    if client is not None:
        return await _do(client)

    async with httpx.AsyncClient(
        headers={"User-Agent": _UA},
        timeout=timeout,
        follow_redirects=True,
    ) as owned:
        return await _do(owned)


async def verify_offer_links(
    urls: list[str],
    *,
    concurrency: int = 6,
    timeout: float = 15.0,
) -> dict[str, LinkCheck]:
    """Check several links at once.

    The results are keyed by the original URL, so the caller can decide
    what to keep and what to drop.
    """
    if not urls:
        return {}

    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def _one(client: httpx.AsyncClient, url: str) -> tuple[str, LinkCheck]:
        async with semaphore:
            return url, await verify_offer_link(url, timeout=timeout, client=client)

    async with httpx.AsyncClient(
        headers={"User-Agent": _UA},
        timeout=timeout,
        follow_redirects=True,
    ) as client:
        pairs = await asyncio.gather(*(_one(client, url) for url in urls))

    return dict(pairs)
