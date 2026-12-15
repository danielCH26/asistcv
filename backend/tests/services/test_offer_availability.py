"""
Tests for offer_availability — the link has to open a live vacancy.

QA on production (2026-12-15) found that 0 of 24 stored links led to a
vacancy: portals answer anonymous clients with a bot wall that bounces to
their homepage, and boards answer 404 when the posting is already closed.
These tests pin the rules that decide that.
"""
from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest

from app.services.offer_availability import (
    LinkCheck,
    verify_offer_link,
    verify_offer_links,
)


class _FakeResponse:
    def __init__(self, status_code: int = 200, text: str = "", url: str = "") -> None:
        self.status_code = status_code
        self.text = text
        self.url = url


class _FakeClient:
    """Answers one canned response per URL."""

    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.requested: list[str] = []

    async def get(self, url: str, **_kwargs: Any) -> Any:
        self.requested.append(url)
        answer = self.responses.get(url)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise AssertionError(f"URL sin respuesta preparada: {url}")
        return answer


_REAL_PAGE = (
    "<html><head><title>Data Engineer</title></head><body>"
    "<h1>Data Engineer</h1><p>About the job</p>"
    "<p>Requirements: Python, Airflow</p>"
    "</body></html>"
)


# ---------------------------------------------------------------------------
# verify_offer_link
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_live_page_is_available() -> None:
    """Una pagina 200 con la vacante es una oferta disponible."""
    url = "https://jobs.lever.co/acme/1"
    client = _FakeClient({url: _FakeResponse(200, _REAL_PAGE, url)})

    result = await verify_offer_link(url, client=client)  # type: ignore[arg-type]

    assert result.ok is True
    assert result.status == 200
    assert result.final_url == url
    assert result.reason == ""


@pytest.mark.asyncio
async def test_a_404_is_not_available() -> None:
    """La vacante ya se cerro: 404."""
    url = "https://jobs.lever.co/acme/1"
    body = "<html><body>Sorry, we couldn't find anything here</body></html>"
    client = _FakeClient({url: _FakeResponse(404, body, url)})

    result = await verify_offer_link(url, client=client)  # type: ignore[arg-type]

    assert result.ok is False
    assert result.status == 404
    assert "404" in result.reason


@pytest.mark.asyncio
async def test_a_closed_posting_is_not_available() -> None:
    """El tablero responde 200 pero dice que la posicion esta cerrada."""
    url = "https://jobs.lever.co/acme/1"
    body = (
        "<html><body><h2>Sorry, we couldn't find anything here</h2>"
        "<p>The job posting you're looking for might have closed.</p></body></html>"
    )
    client = _FakeClient({url: _FakeResponse(200, body, url)})

    result = await verify_offer_link(url, client=client)  # type: ignore[arg-type]

    assert result.ok is False
    assert result.reason == "posicion cerrada"


@pytest.mark.asyncio
async def test_a_bounce_to_the_homepage_is_not_available() -> None:
    """LinkedIn manda al visitante a su portada: eso no es la vacante."""
    url = "https://www.linkedin.com/jobs/view/data-engineer-123"
    body = (
        '<html><head><meta http-equiv="refresh" content="1;url=https://www.linkedin.com" />'
        "</head><body></body></html>"
    )
    client = _FakeClient({url: _FakeResponse(200, body, url)})

    result = await verify_offer_link(url, client=client)  # type: ignore[arg-type]

    assert result.ok is False
    assert result.reason == "redirige a la pagina de inicio"


@pytest.mark.asyncio
async def test_a_refresh_to_another_page_of_the_same_site_is_available() -> None:
    """Un refresh a otra pagina del MISMO sitio no es el rebote a la portada."""
    url = "https://ats.example.com/job/1"
    body = (
        '<html><head><meta http-equiv="refresh" '
        'content="1;url=https://ats.example.com/careers/data-engineer" />'
        "</head><body></body></html>"
    )
    client = _FakeClient({url: _FakeResponse(200, body, url)})

    result = await verify_offer_link(url, client=client)  # type: ignore[arg-type]

    assert result.ok is True


@pytest.mark.asyncio
async def test_a_portal_that_shows_nothing_is_not_available() -> None:
    """El muro anti-bot de un portal responde 200 sin mostrar la vacante."""
    url = "https://www.linkedin.com/jobs/view/data-engineer-123"
    body = "<html><head></head><body><div id='challenge'></div></body></html>"
    client = _FakeClient({url: _FakeResponse(200, body, url)})

    result = await verify_offer_link(url, client=client)  # type: ignore[arg-type]

    assert result.ok is False
    assert result.reason == "el portal no muestra la vacante"


@pytest.mark.asyncio
async def test_a_portal_that_shows_the_vacancy_is_available() -> None:
    """Si el portal de verdad sirve la vacante, se acepta."""
    url = "https://www.linkedin.com/jobs/view/data-engineer-123"
    body = (
        "<html><body><h1>Data Engineer</h1>"
        "<p>About the job</p><p>Requirements: Python, Airflow</p>"
        + "<p>descripcion del puesto con los requisitos del rol</p>" * 40
        + "</body></html>"
    )
    client = _FakeClient({url: _FakeResponse(200, body, url)})

    result = await verify_offer_link(url, client=client)  # type: ignore[arg-type]

    assert result.ok is True


@pytest.mark.asyncio
async def test_a_company_page_does_not_need_the_vacancy_markers() -> None:
    """El dominio de la empresa puede ser una app: no se le exige el texto."""
    url = "https://careers.acme.com/data-engineer"
    body = "<html><body><div id='root'></div></body></html>"
    client = _FakeClient({url: _FakeResponse(200, body, url)})

    result = await verify_offer_link(url, client=client)  # type: ignore[arg-type]

    assert result.ok is True


@pytest.mark.asyncio
async def test_a_transport_error_does_not_kill_the_offer() -> None:
    """Si no se puede comprobar, no se puede afirmar que esté muerto.

    Descartar por no saber sería tirar ofertas que sí están vivas.
    """
    url = "https://jobs.lever.co/acme/1"
    client = _FakeClient({url: TimeoutError("timeout")})

    result = await verify_offer_link(url, client=client)  # type: ignore[arg-type]

    assert result.ok is True
    assert "no verificable" in result.reason


@pytest.mark.asyncio
async def test_a_rate_limited_portal_does_not_kill_the_offer() -> None:
    """Un 429 dice que nos han limitado a nosotros, no que el enlace esté muerto."""
    url = "https://www.linkedin.com/jobs/view/data-engineer-123"
    client = _FakeClient({url: _FakeResponse(429, "Too Many Requests", url)})

    result = await verify_offer_link(url, client=client)  # type: ignore[arg-type]

    assert result.ok is True
    assert "no verificable" in result.reason


@pytest.mark.asyncio
async def test_an_invalid_url_is_not_available() -> None:
    """Una URL que no es http no se puede comprobar."""
    result = await verify_offer_link("javascript:alert(1)")

    assert result.ok is False
    assert result.reason == "url invalida"


# ---------------------------------------------------------------------------
# verify_offer_links
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_checks_every_url_and_keys_by_url() -> None:
    """El resultado viene indexado por la URL original."""
    alive = "https://jobs.lever.co/acme/1"
    dead = "https://jobs.lever.co/acme/2"
    responses = {
        alive: _FakeResponse(200, _REAL_PAGE, alive),
        dead: _FakeResponse(404, "not found", dead),
    }

    class _Ctx:
        async def __aenter__(self):
            return _FakeClient(responses)

        async def __aexit__(self, *_exc: Any) -> bool:
            return False

    with patch("app.services.offer_availability.httpx.AsyncClient", return_value=_Ctx()):
        checks = await verify_offer_links([alive, dead])

    assert set(checks) == {alive, dead}
    assert checks[alive].ok is True
    assert checks[dead].ok is False


@pytest.mark.asyncio
async def test_no_urls_means_no_work() -> None:
    """Sin URLs no se abre ninguna conexion."""
    assert await verify_offer_links([]) == {}


def test_link_check_defaults() -> None:
    """El dataclass tiene valores por defecto razonables."""
    check = LinkCheck(ok=True, final_url="https://x.test/1")
    assert check.status is None
    assert check.reason == ""
