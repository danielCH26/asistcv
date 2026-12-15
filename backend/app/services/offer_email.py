"""
Offer email summary service.

Builds and sends a periodic digest of new job offers to the user.
Uses the existing email_service (Resend) — httpx is NOT reimplemented here.

Design
------
- ``build_offer_summary_html`` is a pure function: same inputs → same outputs,
  no I/O.  This makes it trivially testable without any mocking.
- ``send_offer_summary`` orchestrates: empty offers → no-op (return False);
  otherwise builds the email and delegates to ``send_fn`` (default:
  ``send_email_async`` from email_service).

Parameter contract
------------------
``offers`` is a list of plain dicts — no ORM, no DB session needed:

    {
        "title":   str,
        "company": str,
        "url":     str,
        "snippet": str,
        "score":   float,   # 0.0 – 1.0
    }

Rationale: more testable, no model dependency, aligns with how offers
arrive from the search pipeline.
"""

from __future__ import annotations

from typing import Any, Protocol

from app.core import brand
from app.core.logging import get_logger
from app.services import email_service

_logger = get_logger("app.services.offer_email")


# ---------------------------------------------------------------------------
# Subject / body framing by frequency
# ---------------------------------------------------------------------------

_SUBJECT_TPL = "eptus: {n} {label} para ti"
_OFFER_TPL = """
<h3><a href="{url}">{title}</a></h3>
<p><strong>{company}</strong> — Score: {score:.0%}</p>
<p>{snippet}</p>
"""

_FREQUENCY_BODY_TPL: dict[str, str] = {
    "daily": "<p>Estas son tus ofertas diarias:</p>",
    "weekly": "<p>Este es tu resumen semanal de ofertas:</p>",
}

_FREQUENCY_TEXT_TPL: dict[str, str] = {
    "daily": "Estas son tus ofertas diarias:",
    "weekly": "Este es tu resumen semanal de ofertas:",
}

#: Pie del aviso. El remitente actual de eptus es una direccion de Gmail
#: reescrita por el proveedor de correo, asi que el mensaje puede llegar a
#: "Promociones" o a la carpeta de spam en vez de a la bandeja. Decirlo en
#: el propio correo es la diferencia entre "no me llego" y "lo tengo aqui".
_FOOTER_HTML = (
    "<hr>"
    f'<p style="font-size:12px;color:{brand.INK_MUTED}">'
    "Recibes este aviso porque pediste alertas de ofertas en eptus. "
    "Si no lo encuentras en tu bandeja, revisa las carpetas de spam y "
    "promociones. Puedes cambiar la frecuencia o desactivarlos desde "
    "Preferencias de ofertas."
    "</p>"
)

_FOOTER_TEXT = (
    "Recibes este aviso porque pediste alertas de ofertas en eptus. "
    "Si no lo encuentras en tu bandeja, revisa las carpetas de spam y "
    "promociones. Puedes cambiar la frecuencia o desactivarlos desde "
    "Preferencias de ofertas."
)


def _plural_label(n: int) -> tuple[str, str]:
    """Return (subject_label, body_framing) for the given count."""
    if n == 1:
        return ("nueva oferta", "oferta")
    return ("nuevas ofertas", "ofertas")


# ---------------------------------------------------------------------------
# Pure builder
# ---------------------------------------------------------------------------


def build_offer_summary_html(
    offers: list[dict[str, Any]],
    frequency: str = "daily",
) -> tuple[str, str]:
    """
    Build the email subject and HTML body for an offer digest.

    Args:
        offers:    List of offer dicts (title, company, url, snippet, score).
        frequency: ``"daily"`` or ``"weekly"`` — changes framing only.

    Returns:
        A ``(subject, html_body)`` tuple.  ``html_body`` includes the
        frequency intro and one block per offer.

    No I/O — pure function, fully deterministic.
    """
    n = len(offers)
    label, _ = _plural_label(n)
    subject = _SUBJECT_TPL.format(n=n, label=label)

    framing = _FREQUENCY_BODY_TPL.get(frequency, _FREQUENCY_BODY_TPL["daily"])
    offer_blocks = "".join(
        _OFFER_TPL.format(
            title=o.get("title", ""),
            company=o.get("company", ""),
            url=o.get("url", ""),
            snippet=o.get("snippet", ""),
            score=o.get("score", 0.0),
        )
        for o in offers
    )

    html = f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{subject}</title>
</head>
<body>
<p>{brand.brand_lockup()}</p>
{framing}
{offer_blocks}
{_FOOTER_HTML}
</body>
</html>"""

    return subject, html


def build_offer_summary_text(
    offers: list[dict[str, Any]],
    frequency: str = "daily",
) -> str:
    """Plain-text version of the digest.

    A text alternative is not decoration: providers and Gmail penalise
    HTML-only mail (``MIME_HTML_ONLY`` in SpamAssassin) and some filters
    drop it outright. It is also the only part a text-only client can
    render.

    Args:
        offers:    List of offer dicts (title, company, url, snippet, score).
        frequency: ``"daily"`` or ``"weekly"`` — changes the framing line.

    Returns:
        The plain-text body. No I/O — pure function, fully deterministic.
    """
    framing = _FREQUENCY_TEXT_TPL.get(frequency, _FREQUENCY_TEXT_TPL["daily"])

    lines: list[str] = [brand.NAME, "", framing]
    for offer in offers:
        lines.append("")
        lines.append(offer.get("title", ""))
        company = offer.get("company", "")
        score = offer.get("score", 0.0)
        lines.append(f"{company} - Score: {score:.0%}")
        snippet = offer.get("snippet", "")
        if snippet:
            lines.append(snippet)
        lines.append(offer.get("url", ""))

    lines.append("")
    lines.append(_FOOTER_TEXT)

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Protocol so tests can inject a no-I/O mock
# ---------------------------------------------------------------------------


class SendEmailFn(Protocol):
    """Signature compatible with email_service.send_email_async."""

    async def __call__(
        self,
        to: str,
        subject: str,
        html_body: str,
        text_body: str | None = None,
    ) -> bool: ...


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


async def send_offer_summary(
    email_to: str,
    offers: list[dict[str, Any]],
    *,
    frequency: str = "daily",
    send_fn: SendEmailFn | None = None,
) -> bool:
    """
    Send an offer summary email to ``email_to``.

    Args:
        email_to:  Destination address.
        offers:    List of offer dicts (title, company, url, snippet, score).
        frequency: ``"daily"`` or ``"weekly"`` — framing in subject/body.
        send_fn:   Injectable async send function.  Defaults to
                   ``email_service.send_email_async``.

    Returns:
        ``True`` if the email was sent (or the caller's send_fn returned
        ``True``); ``False`` if there were no offers to send or the
        underlying call returned ``False``.
    """
    if not offers:
        _logger.debug("send_offer_summary_skipped_no_offers", email_to=email_to)
        return False

    if send_fn is None:
        send_fn = email_service.send_email_async

    subject, html_body = build_offer_summary_html(offers, frequency=frequency)
    text_body = build_offer_summary_text(offers, frequency=frequency)

    result = await send_fn(
        to=email_to, subject=subject, html_body=html_body, text_body=text_body
    )
    if not result:
        _logger.warning(
            "send_offer_summary_failed",
            email_to=email_to,
            offer_count=len(offers),
        )
    return result
