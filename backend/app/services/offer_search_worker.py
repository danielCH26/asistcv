"""
Offer search pipeline — search → rank → persist.

Runs for one user per invocation (called by the cron scheduler).

Flow
----
1. Load the ``User`` row (no profile → short-circuit with empty result).
2. Check staleness via ``is_stale`` — stale or error → result with
   ``skipped_stale=True`` (no Tavily call).
3. Build the search query from the user's ``Profile.skills``.
4. Call ``search_client.search(query)``.
5. Classify with the LLM: keep only the vacancies a COMPANY publishes and
   extract which company publishes each one. Without the LLM (or with a
   malformed answer) the heuristics of the module take over.
6. Drop every result that cannot be attributed to a company: those are
   people's posts, and the product only surfaces company-published jobs.
7. Rank each result by cosine similarity of its snippet embedding
   against the profile embedding (re-embed on-demand if NULL or model
   mismatch — mirrors the ``match.py`` pattern).
8. Filter results below ``settings.offer_search_min_score``.
9. Deduplicate by URL: ``SELECT url FROM job_offers WHERE owner_user_id``.
10. Persist new ``JobOffer`` rows (status="new", ``search_query``,
    ``company``).
11. ``UPDATE users SET offer_preferences`` → ``last_offer_run_at = now()``.
12. Structured log ``offer_search_run {found, new_offers, skipped_stale, user_id}``.

RLS is respected throughout via ``set_rls_user``.

Errors
------
- Tavily errors (``OfferSearchAuthError``, ``OfferSearchRateLimitError``,
  ``OfferSearchTimeoutError``…) propagate to the caller — the cron
  handler decides retry / alert policy.
- DB errors propagate as ``SQLAlchemyError`` (caller wraps with context).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import select

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import JobOffer, Profile, User
from app.llm.base import LLMProvider
from app.services.offer_availability import verify_offer_links
from app.services.offer_prefs import OfferPrefs, get_offer_prefs, is_stale
from app.services.offer_search_client import (
    OfferSearchResult,
)
from app.services.rls_context import set_rls_user

logger = get_logger("app.services.offer_search_worker")

# ---------------------------------------------------------------------------
# LLM prompt constants for query refinement and result classification
# ---------------------------------------------------------------------------

_QUERY_REFINEMENT_SYSTEM = """Eres un asistente que genera queries de búsqueda para encontrar
vacantes publicadas por EMPRESAS.

REGLAS ESTRICTAS:
1. Usa SOLO las skills/experiencia del perfil del candidato. NO inventes skills.
2. Genera DOS queries cortas y específicas (máximo 10-12 palabras cada una):
   · "query_en": en inglés, para el mercado global de remoto.
   · "query_es": en español, para el mercado hispanohablante.
3. Cada query debe buscar VACANTES QUE PUBLICA UNA EMPRESA (su página de empleo, su tablero de
   ofertas, o la ficha de una vacante en un portal donde se nombra a la empresa), NO publicaciones
   de personas.
4. Incluye términos como "vacante", "empleo", "hiring", "careers", "job opening" y "remote" en
   AMBAS queries: así se llega a los portales de las empresas y a las vacantes remotas.
5. No incluyas: "search", "page", "portal", "reddit", "forum".
6. Responde ÚNICAMENTE con JSON válido: {"query_en": "...", "query_es": "..."}"""

_QUERY_REFINEMENT_USER_TEMPLATE = """## Perfil del candidato:
Skills: {skills}
Experiencia: {experience}

Genera una query de búsqueda específica para encontrar vacantes publicadas por empresas."""

_CLASSIFY_RESULTS_SYSTEM = """Eres un clasificador de resultados de búsqueda de empleo.

De los resultados solo nos interesan las VACANTES QUE PUBLICA UNA EMPRESA. Todo lo demás se
descarta: no son ofertas de empresa, son personas hablando.

REGLAS ESTRICTAS:
1. Una oferta es válida si la EMPRESA que contrata está identificada y publica la vacante: su
   página de empleo, su tablero de ofertas (Greenhouse, Lever, Ashby, Workable), o la ficha de una
   vacante en un portal donde se nombra a la empresa.
2. DESCARTAR: publicaciones de personas (LinkedIn personal, X, Facebook, blogs personales, Reddit,
   foros), artículos, noticias, páginas de empresa sin una vacante concreta, portales de listado
   sin vacante, páginas de búsqueda de empleo y agregadores sin empresa identificable.
3. DESCARTAR también las PÁGINAS DE LISTADO: una pantalla que anuncia muchas vacantes
   ("Now Hiring: 5,000 jobs", "50 Airflow Job Vacancies in Remote", "Empleos de Data Engineer").
   Una vacante es UNA: la que publica una empresa concreta.
4. Para cada oferta válida devuelve un objeto con:
   · "index": el índice del resultado tal como aparece en la lista.
   · "company": el NOMBRE DE LA EMPRESA que CONTRATA (solo la empresa: sin "en", "@",
     cargo, ubicación ni coletillas). NO puede ser el portal donde se publica: si la vacante
     aparece en LinkedIn, Indeed, Glassdoor o similar, la empresa es la que contrata, no el
     portal. Búscala en el título y en el contenido de la página. No la inventes: si no puedes
     identificar a la empresa que contrata, descarta el resultado.
   · "title": el nombre del puesto, sin la empresa ni la ubicación (ej. "Senior Backend Engineer").
5. Si el resultado trae el CONTENIDO de la página, úsalo: si no hay descripción del puesto ni
   requisitos, es una publicación o un listado, y se descarta. Publicar "We are hiring" no basta
   para que algo sea una vacante: tiene que ser el puesto de una empresa concreto.
6. NO incluyas en la respuesta los resultados descartados.
7. Responde ÚNICAMENTE con JSON válido:
   {"results": [{"index": 0, "company": "Acme Corp", "title": "Senior Backend Engineer"}]}
8. Si NINGÚN resultado es una vacante publicada por una empresa, responde: {"results": []}"""

_CLASSIFY_RESULTS_USER_TEMPLATE = """## Resultados de búsqueda:
{results}

Identifica cuáles son vacantes publicadas por una EMPRESA (mantener, con su empresa y su puesto) y
cuáles no (descartar)."""

# Default minimum score for an offer to be persisted.
_DEFAULT_MIN_SCORE = 40

# Query template: interpolate the user's skills.
_SEARCH_QUERY_TEMPLATE = "jobs for {skills} remote"


# ---------------------------------------------------------------------------
# Extracción de la empresa que publica la vacante
# ---------------------------------------------------------------------------
# La regla del producto es que las ofertas las publica una EMPRESA. El LLM
# identifica esa empresa leyendo título, URL y snippet; estas heurísticas son
# el respaldo cuando el LLM no está disponible (Groq es free tier y se
# agota) o cuando su respuesta no trae la empresa.
#
# Sin empresa atribuible la oferta se descarta: es exactamente el caso de los
# posts de personas que el usuario pidió no ver.

# Palabras que delatan un cargo. Sirven para resolver el orden ambiguo de
# "Cargo - Empresa" / "Empresa - Cargo": la parte que parece un cargo es el
# cargo, la otra es la empresa.
_ROLE_HINTS = (
    "senior", "semi-senior", "junior", "lead", "principal", "staff", "intern",
    "practicante", "pasante", "trainee", "aprendiz", "coordinator", "coordinador",
    "developer", "engineer", "analyst", "designer", "architect", "consultant",
    "specialist", "manager", "scientist", "devops", "sre", "qa", "software",
    "backend", "frontend", "full stack", "web", "mobile", "data", "product",
    "marketing", "sales", "technician", "support", "recruiter",
    "desarrollador", "ingeniero", "analista", "diseñador", "arquitecto",
    "consultor", "especialista", "gerente", "cientifico", "tecnico", "técnico",
    "investigador", "promotor", "auxiliar", "ejecutor", "supervisor",
)

# "Empresa confidencial" no identifica a ninguna empresa: la oferta no se
# puede atribuir a una empresa que publica empleo, así que no se guarda.
_ANONYMOUS_COMPANY_RE = re.compile(
    r"^(?:(?:empresa|company|compania|compañía)\s+)?"
    r"(?:confidencial(?:e)?|anonymous|confidential|sin\s+empresa|oculto|hidden|n/?a)$",
    re.IGNORECASE,
)

# Rótulos genéricos que no son empresas: "Oferta de empleo: vendedor" no
# atribuye la vacante a ninguna empresa.
_GENERIC_COMPANY_RE = re.compile(
    r"^(?:ofertas?\s+de\s+(?:empleo|trabajo)|vacantes?|empleo|trabajo|"
    r"se\s+busca|busco|buscamos|oportunidad(?:es)?|puesto|vacante)$",
    re.IGNORECASE,
)

# Tokens que delatan una empresa (y no el nombre de una persona). Si el
# sujeto de un anuncio lleva uno, es una empresa; si no, y encima son dos
# palabras con mayúscula inicial, es una persona: "María González busca
# devs" no es una oferta de empresa.
_COMPANY_KEYWORDS = (
    "corp", "corporation", "inc", "ltd", "llc", "s.a", "s.l", "srl", "group",
    "grupo", "company", "co", "technologies", "technology", "tech", "labs",
    "laboratories", "software", "solutions", "systems", "services", "global",
    "industries", "digital", "analytics", "consulting", "agency", "studio",
    "bank", "banco", "health", "media", "capital", "partners", "ventures",
    "holdings", "enterprise", "data", "networks", "retail", "university",
    "hospital", "foundation", "institute", "asociación", "association",
)

# Páginas personales: un post de una persona, no la vacante de una empresa.
_PERSON_URL_RE = re.compile(
    r"(linkedin\.com/(?:in|posts|profile)|facebook\.com|instagram\.com|"
    r"reddit\.com|x\.com/|twitter\.com|medium\.com|substack\.com|blogspot\.|"
    r"wordpress\.com|t\.me/)",
    re.IGNORECASE,
)

# Tableros de ofertas de empresas (ATS): en la URL, el primer segmento es el
# identificador de la empresa, así que el nombre se puede deducir.
_ATS_HOSTS = {
    "jobs.lever.co",
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "jobs.ashbyhq.com",
    "apply.workable.com",
    "jobs.workable.com",
    "careers.smartrecruiters.com",
    "jobs.smartrecruiters.com",
    "jobs.jobvite.com",
    "careers.jobvite.com",
}

# Portales de empleo y agregadores: su URL no dice nada de la empresa (el
# identificador es el de la vacante), así que no se pueden usar para deducirla.
_BOARD_HOSTS = {
    "linkedin.com",
    "indeed.com",
    "computrabajo.com.co",
    "occtalent.com",
    "remoteok.com",
    "weworkremotely.com",
    "glassdoor.com",
    "ziprecruiter.com",
    "monster.com",
    "infojobs.net",
    "pracajobs.pl",
    "jobsite.co.uk",
    "totaljobs.com",
    "jobstreet.com",
    "elempleo.com",
    "co.computrabajo.com",
}

# Nombres de portales: no son empresas que contratan. Cuando el LLM (o una
# heuristica) devuelve uno de estos como "empresa", la oferta se atribuye a
# quien publica la vacante, no al portal donde aparece.
_PORTAL_COMPANY_NAMES = {
    "linkedin",
    "linkedin jobs",
    "linkedin job",
    "empleos de linkedin",
    "empleos linkedin",
    "indeed",
    "glassdoor",
    "ziprecruiter",
    "monster",
    "infojobs",
    "computrabajo",
    "elempleo",
    "jobstreet",
    "job site",
    "jobsite",
    "totaljobs",
    "remoteok",
    "weworkremotely",
    "we work remotely",
    "talents.vaia",
    "vaia",
    "jobicy",
    "jooble",
    "pracajobs",
    "empleo.co",
    "openc.work",
    "recruit",
    "recruitee",
    "jobget",
    "naukri",
}

# Paginas de listado: una pantalla con MUCHAS vacantes, no una vacante.
_LISTING_URL_RE = re.compile(
    r"(indeed\.[a-z.]+/q-|indeed\.[a-z.]+/jobs\?|/jobs\?|/jobs/search|"
    r"/job-search|/vacancies\?|/jobs/remote-|/jobs/l/|/search/jobs)",
    re.IGNORECASE,
)

# Titulos de listado: "50 Airflow Job Vacancies in Remote", "Now Hiring:
# 5,000 Data Engineer Jobs". Un numero seguido de "jobs/vacancies" delata
# una pantalla de resultados, no una vacante.
_LISTING_TITLE_RE = re.compile(
    r"^\s*(?:now\s+hiring:?\s*)?\d[\d.,]*\s+"
    r"(?:[^\d]{0,40}?\b)?"
    r"(?:jobs?|vacancies|vacantes|empleos|oportunidades|positions?)\b",
    re.IGNORECASE,
)


def _es_url_de_listado(url: str) -> bool:
    """True si la URL es una pantalla de listado, no la ficha de una vacante."""
    return bool(_LISTING_URL_RE.search(url or ""))


def _es_titulo_de_listado(title: str) -> bool:
    """True si el titulo anuncia un conjunto de vacantes, no una vacante."""
    return bool(_LISTING_TITLE_RE.match((title or "").strip()))


def _es_nombre_de_portal(company: str) -> bool:
    """True si el "nombre de empresa" es en realidad un portal de empleo."""
    name = re.sub(r"\s+", " ", (company or "").strip().lower())
    name = re.sub(r"[^a-z0-9áéíóúñ ]+", " ", name).strip()
    if not name:
        return True
    if name in _PORTAL_COMPANY_NAMES:
        return True
    # "empleos de linkedin", "linkedin jobs" ya estan arriba; aqui solo
    # cubrimos sufijos: "linkedin", "linkedin jobs".
    return name.split(" ")[0] in _PORTAL_COMPANY_NAMES


def _looks_like_role(text: str) -> bool:
    """True si el texto parece el nombre de un cargo y no de una empresa."""
    low = text.lower()
    return any(hint in low for hint in _ROLE_HINTS)


def _looks_like_person(name: str) -> bool:
    """True si el texto parece el nombre de una persona y no de una empresa.

    Solo se activa con dos palabras en mayúscula inicial y sin ninguna marca
    de empresa: "María González" es una persona, "Acme Corp" y "Banco
    Santander" son empresas. Ante la duda se descarta la oferta, porque
    mostrar a una persona como empresa es justo lo que no debe pasar.
    """
    words = [w for w in re.split(r"\s+", name.strip()) if w]
    if len(words) != 2:
        return False
    if not all(w[:1].isupper() for w in words):
        return False
    low = name.lower()
    return not any(kw in low for kw in _COMPANY_KEYWORDS)


def _clean_company(raw: str | None) -> str:
    """Normaliza el nombre de la empresa.

    Devuelve "" cuando el texto no identifica a una empresa (vacío, demasiado
    largo, un rótulo anónimo como "Empresa confidencial" o genérico como
    "Oferta de empleo"): en ese caso la oferta no es atribuible y el pipeline
    la descarta.
    """
    if not raw:
        return ""
    name = re.sub(r"\s+", " ", raw).strip(" \t\r\n-–—|·:,")
    # Quita la coletilla de modalidad o ubicación: "Acme Corp (Remote)".
    name = re.sub(r"\s*[\(（][^)）]{0,40}[\)）]\s*$", "", name).strip()
    if not name or len(name) > 120:
        return ""
    if _ANONYMOUS_COMPANY_RE.match(name) or _GENERIC_COMPANY_RE.match(name):
        return ""
    return name


def _es_url_de_persona(url: str) -> bool:
    """True si la URL es un perfil o un post personal, no la vacante de una empresa."""
    return bool(_PERSON_URL_RE.search(url or ""))


def _company_and_title_from_title(title: str) -> tuple[str, str]:
    """Deduce la empresa y el puesto a partir del título del resultado.

    Devuelve ("", "") cuando el título no nombra a una empresa. Formatos
    reconocidos:

      · "Senior Backend Engineer at Acme Corp" → ("Acme Corp", "Senior Backend Engineer")
      · "Senior Backend Engineer, Acme Corp"    → ("Acme Corp", "Senior Backend Engineer")
      · "Acme Corp - Senior Backend Engineer"    → ("Acme Corp", "Senior Backend Engineer")
      · "Senior Backend Engineer - Acme Corp"    → ("Acme Corp", "Senior Backend Engineer")
      · "Acme Corp está contratando un Backend"  → ("Acme Corp", "Backend")
    """
    raw = re.sub(r"\s+", " ", title or "").strip()
    if not raw:
        return "", ""

    # "Cargo at Empresa" / "Cargo @ Empresa"
    m = re.search(r"\s+(?:at|@)\s+(?P<company>[^,|·\-–—]+)$", raw, re.IGNORECASE)
    if m:
        company = _clean_company(m.group("company"))
        if company:
            return company, raw[: m.start()].strip(" ,;|-–—")

    # "Empresa está contratando un Cargo" / "Empresa is hiring a Cargo"
    m = re.match(
        r"^(?P<company>.{2,80}?)\s+"
        r"(?:está\s+contratando|esta\s+contratando|is\s+hiring|busca|buscamos|contrata)\s+"
        r"(?:un|una|a|an|the)?\s*(?P<role>.+)$",
        raw,
        re.IGNORECASE,
    )
    if m:
        subject = m.group("company").strip()
        # "María González busca devs" es una persona buscando, no una empresa
        # contratando: con el mismo patrón de texto, el sujeto decide.
        if _looks_like_person(subject):
            return "", ""
        company = _clean_company(subject)
        if company:
            return company, m.group("role").strip(" ,;|-–—")

    # "Cargo, Empresa" / "Cargo - Empresa" / "Empresa - Cargo" / "Empresa | Cargo"
    m = re.match(r"^(?P<a>[^,|·\-–:]{2,80})\s*[,|·\-–:]\s*(?P<b>[^,|·\-–:]{2,80})$", raw)
    if m:
        a, b = m.group("a").strip(), m.group("b").strip()
        if _looks_like_role(a) and not _looks_like_role(b):
            company, role = b, a
        elif _looks_like_role(b) and not _looks_like_role(a):
            company, role = a, b
        else:
            # Sin pistas: los títulos de las páginas de empleo suelen venir
            # como "Empresa - Cargo", así que la primera parte es la empresa.
            company, role = a, b
        company = _clean_company(company)
        if company:
            return company, role

    return "", ""


def _company_from_url(url: str) -> str:
    """Deduce la empresa a partir de la URL, como último recurso.

    Solo funciona en los tableros de ofertas de empresas (ATS), donde el primer
    segmento de la URL es el identificador de la empresa ("jobs.lever.co/
    acme-corp/…"). En los portales de empleo el identificador es el de la
    vacante, así que no se intenta: sería inventar.
    """
    if not url:
        return ""
    m = re.match(r"^https?://([^/?#]+)(/[^?#]*)", url.strip(), re.IGNORECASE)
    if not m:
        return ""
    host = m.group(1).lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    path = m.group(2)

    if host in _ATS_HOSTS:
        slug = path.strip("/").split("/")[0]
        if slug and slug.lower() not in _BOARD_HOSTS:
            return _clean_company(slug.replace("-", " ").replace("_", " ").title())
        return ""

    # Un portal de empleo no dice nada de la empresa: su URL lleva el
    # identificador de la vacante, no el nombre de quien contrata.
    if _es_portal(host):
        return ""

    # Dominio propio de la empresa: "jobs.acme.com" → "Acme". Se excluyen las
    # palabras genéricas de los dominios de empleo.
    parts = host.split(".")
    if len(parts) >= 2:
        label = parts[-2] if parts[-2] not in ("com", "co", "com.co", "net", "org") else parts[0]
        generic = {
            "jobs", "job", "career", "careers", "work", "working", "employment",
            "talent", "recruit", "recruiting", "hire", "hiring", "board",
            "boards", "portal", "app", "apply", "hr", "people", "blog", "www",
            "empleo", "trabajo", "vacantes",
        }
        if label and label not in generic and not label.endswith("jobs"):
            return _clean_company(label.replace("-", " ").title())
    return ""


def _es_portal(host: str) -> bool:
    """True si el host es un portal de empleo (no dice nada de la empresa)."""
    return any(host == b or host.endswith("." + b) for b in _BOARD_HOSTS)


def _con_empresa(
    results: list[OfferSearchResult],
) -> tuple[list[OfferSearchResult], int]:
    """Deja solo los resultados atribuibles a una empresa.

    Completa la empresa con las heurísticas cuando el LLM no la trajo y
    devuelve también cuántos resultados quedaron fuera por no tener empresa:
    son las publicaciones de personas y las páginas sin empresa, que es
    justo lo que no debe llegar al usuario.
    """
    con: list[OfferSearchResult] = []
    sin_empresa = 0
    for r in results:
        if _es_url_de_persona(r.url):
            # Perfil o post personal: aunque el título parezca el de una
            # vacante, lo publica una persona y no una empresa.
            sin_empresa += 1
            continue
        if _es_url_de_listado(r.url) or _es_titulo_de_listado(r.title):
            # Una pantalla con muchas vacantes no es una vacante.
            sin_empresa += 1
            continue
        # "LinkedIn" o "Indeed" no son empresas que contratan: si el LLM
        # devolvio el portal como empresa, se busca la real en el titulo.
        if _es_nombre_de_portal(r.company or ""):
            r.company = ""
        if not r.company:
            company, title = _company_and_title_from_title(r.title)
            if not company:
                company = _company_from_url(r.url)
            if company and not _es_nombre_de_portal(company):
                r.company = company
                if title:
                    r.title = title
        if r.company:
            con.append(r)
        else:
            sin_empresa += 1
    return con, sin_empresa


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OfferRunResult:
    """Outcome of one ``run_offer_search`` invocation."""

    found: int = 0
    """Total results returned by Tavily."""
    new_offers: int = 0
    """Offers actually persisted (after dedup + threshold filter)."""
    skipped_stale: bool = False
    """``True`` when staleness check prevented the Tavily call."""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def run_offer_search(
    user_id: int,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    search_client,  # ``TavilyOfferSearchClient`` or test mock
    embedding_provider: LLMProvider,
    llm_provider: LLMProvider | None = None,
    *,
    now: datetime | None = None,
    force: bool = False,
) -> OfferRunResult:
    """Run the offer-search pipeline for one user.

    Args:
        user_id: Primary key of the user to process.
        session_factory: Async session maker (injected for testability).
        settings: Application settings (``resolved_embedding_model``,
            ``offer_search_max_results``, ``offer_search_min_score``).
        search_client: Tavily client (or test mock).
        embedding_provider: Provider that produces embeddings (Gemini, HF,
            or mock — must implement ``LLMProvider``).
        llm_provider: Optional; reserved for future query-enhancement
            via LLM (not used in this slice).
        now: Reference timestamp (UTC); defaults to ``datetime.now(timezone.utc)``.
            Exists so tests get deterministic ordering without mocking ``datetime``.

    Returns:
        ``OfferRunResult`` with counts and the ``skipped_stale`` flag.

    Raises:
        ``OfferSearchTimeoutError`` and subclasses: Tavily errors propagate.
        ``SQLAlchemyError``: DB errors propagate.
    """
    from datetime import datetime as _dt

    if now is None:
        now = _dt.now(UTC)

    t0 = time.monotonic()

    # Step 1: load user + profile.
    user, profile = await _get_user_and_profile(user_id, session_factory)

    if profile is None:
        logger.warning(
            "offer_search_no_profile",
            user_id=user_id,
        )
        return OfferRunResult(found=0, new_offers=0, skipped_stale=False)

    # Step 2: staleness check (before any I/O). A manual run passes
    # force=True: explicit user intent to search NOW overrides the
    # frequency window — the staleness gate is for the automatic catch-up.
    #
    # ``is_stale`` means "a run is DUE" (see offer_prefs.is_stale): it is
    # True when the last run is absent or older than frequency_hours. The
    # skip condition is therefore the NEGATION of it. Skipping when it is
    # stale inverts the cron: it would skip exactly the users who are due
    # and search the ones whose last run is still fresh.
    prefs = get_offer_prefs(user)
    if not force and not is_stale(user, prefs, now):
        # Last run is still inside the frequency window — skip the search.
        logger.info(
            "offer_search_run",
            user_id=user_id,
            found=0,
            new_offers=0,
            skipped_stale=True,
            duration_ms=round((time.monotonic() - t0) * 1000),
        )
        return OfferRunResult(found=0, new_offers=0, skipped_stale=True)

    # Step 3a: build base query from skills + the user's stored filters.
    base_query = _build_query(profile, prefs.filters)

    # Step 3b: optionally refine query with LLM. The LLM returns one query
    # per market (English and Spanish); both are searched and the results
    # merged, so the candidate sees the global and the regional market.
    use_llm_query = getattr(settings, "offer_search_llm_query", True)
    queries: list[str] = []
    if use_llm_query and llm_provider is not None:
        query_en, query_es = await _refine_query_with_llm(llm_provider, profile)
        queries = [q for q in (query_en, query_es) if q]
        logger.info(
            "offer_search_query_refined",
            user_id=user_id,
            base_query=base_query,
            refined_query=queries,
        )
    if not queries:
        queries = [base_query]
    # La query refinada no conoce los filtros del usuario: se aplican
    # aqui para que no se pierdan.
    queries = [_apply_filters(q, prefs.filters) for q in queries]
    # Deduplicar: con dos idiomas la misma query puede repetirse.
    queries = list(dict.fromkeys(queries))

    # top_n es "maximo de ofertas por corrida": acota tambien la busqueda
    # (y los creditos de Tavily que se gastan).
    max_results = getattr(settings, "offer_search_max_results", 10)
    if prefs.top_n > 0:
        max_results = min(max_results, prefs.top_n)

    # Step 4: parse include_domains from settings (comma-separated string → list).
    include_domains: list[str] | None = None
    domains_setting = getattr(settings, "offer_search_include_domains", None)
    if domains_setting and isinstance(domains_setting, str) and domains_setting.strip():
        include_domains = [d.strip() for d in domains_setting.split(",") if d.strip()]

    # Step 5: Tavily search, one call per market (errors propagate).
    raw_results: list[OfferSearchResult] = []
    seen_urls: set[str] = set()
    for q in queries:
        for r in await search_client.search(
            q, max_results=max_results, include_domains=include_domains
        ):
            if r.url in seen_urls:
                continue
            seen_urls.add(r.url)
            r.search_query = q
            raw_results.append(r)
    found = len(raw_results)

    if found == 0:
        # No results — still record the run so we don't re-query immediately.
        await _update_last_run_at(user_id, session_factory, prefs, now)
        logger.info(
            "offer_search_run",
            user_id=user_id,
            found=0,
            new_offers=0,
            skipped_stale=False,
            duration_ms=round((time.monotonic() - t0) * 1000),
        )
        return OfferRunResult(found=0, new_offers=0, skipped_stale=False)

    # Step 5b: classify the results with the LLM — keep only the vacancies a
    # COMPANY publishes and extract which company publishes each one.
    use_llm_classify = getattr(settings, "offer_search_llm_classify", True)
    sin_empresa = 0
    if use_llm_classify and llm_provider is not None:
        raw_results = await _classify_results_with_llm(llm_provider, raw_results)
        logger.info(
            "offer_search_results_classified",
            user_id=user_id,
            original_count=found,
            classified_count=len(raw_results),
        )
        # Update found count to reflect filtered results
        found = len(raw_results)
        if found == 0:
            await _update_last_run_at(user_id, session_factory, prefs, now)
            logger.info(
                "offer_search_run",
                user_id=user_id,
                found=0,
                new_offers=0,
                skipped_stale=False,
                duration_ms=round((time.monotonic() - t0) * 1000),
            )
            return OfferRunResult(found=found, new_offers=0, skipped_stale=False)

    # Step 5c: every offer must be attributable to a company. What cannot be
    # attributed (people's posts, pages without a company) is discarded here:
    # the product rule is that offers come from companies that publish jobs.
    raw_results, sin_empresa = _con_empresa(raw_results)
    if sin_empresa:
        logger.info(
            "offer_search_results_without_company",
            user_id=user_id,
            discarded=sin_empresa,
            kept=len(raw_results),
        )
    found = len(raw_results)
    if found == 0:
        await _update_last_run_at(user_id, session_factory, prefs, now)
        logger.info(
            "offer_search_run",
            user_id=user_id,
            found=0,
            new_offers=0,
            skipped_stale=False,
            duration_ms=round((time.monotonic() - t0) * 1000),
        )
        return OfferRunResult(found=found, new_offers=0, skipped_stale=False)

    # Step 6: profile embedding (re-embed on-demand).
    profile_emb = await _get_profile_embedding(
        profile, embedding_provider, settings, user_id
    )
    min_score = getattr(settings, "offer_search_min_score", _DEFAULT_MIN_SCORE)

    # Step 7: rank + filter.
    ranked = await _rank_results(raw_results, profile_emb, embedding_provider, min_score)

    # Step 7b: the link has to open a live vacancy. QA on production showed
    # that 0 of 24 stored links did: portals answer anonymous clients with a
    # bot wall (the candidate lands on the portal's homepage instead of the
    # vacancy) and boards answer 404 when the posting is already closed.
    # A dead link is not an offer, so it is dropped before it is stored.
    ranked = await _keep_available(ranked, settings)

    # Step 7c: deduplicate against existing URLs for this user.
    existing_urls: set[str] = await _get_existing_urls(user_id, session_factory)
    to_persist = [pair for pair in ranked if pair[1].url not in existing_urls]

    # Step 8: persist new offers.
    new_offers = await _persist_offers(
        user_id, to_persist, session_factory, queries[0] if queries else ""
    )

    # Step 9: record last run.
    await _update_last_run_at(user_id, session_factory, prefs, now)

    duration_ms = round((time.monotonic() - t0) * 1000)
    logger.info(
        "offer_search_run",
        user_id=user_id,
        found=found,
        new_offers=new_offers,
        sin_empresa=sin_empresa,
        skipped_stale=False,
        duration_ms=duration_ms,
    )

    # Step 10: digest por email (daily/weekly segun la preferencia del
    # usuario). Sin ofertas nuevas no hay nada que resumir; el fallo del
    # correo nunca rompe la corrida.
    if new_offers > 0:
        try:
            await _maybe_send_digest(
                user=user,
                prefs=prefs,
                session_factory=session_factory,
                now=now,
            )
        except Exception as exc:  # noqa: BLE001 — el digest es un extra
            logger.warning(
                "offer_digest_failed",
                user_id=user_id,
                error=type(exc).__name__,
            )

    return OfferRunResult(found=found, new_offers=new_offers, skipped_stale=False)


# ---------------------------------------------------------------------------
# Step helpers
# ---------------------------------------------------------------------------


async def _keep_available(
    ranked: list[tuple[int | None, OfferSearchResult]],
    settings: Settings,
) -> list[tuple[int | None, OfferSearchResult]]:
    """Drop the offers whose link does not open a live vacancy.

    The QA on production (2026-12-15) found that **0 of 24** links stored in
    the previous two days led to a vacancy: the portals answer anonymous
    clients with a bot wall that bounces to their homepage, and the boards
    answer ``404`` when the posting has already been closed.

    A link that does not open the vacancy is not an offer, so it is dropped
    before it reaches the user. The URL that survives is the final one after
    redirects, which is the one worth storing.

    Can be turned off with ``OFFER_SEARCH_VERIFY_LINKS=false`` (it costs one
    HTTP request per candidate offer, but no search credits).
    """
    if not ranked:
        return ranked
    if not getattr(settings, "offer_search_verify_links", True):
        return ranked

    checks = await verify_offer_links([result.url for _, result in ranked])

    kept: list[tuple[int | None, OfferSearchResult]] = []
    dropped = 0
    reasons: dict[str, int] = {}
    for score, result in ranked:
        check = checks.get(result.url)
        if check is None:
            kept.append((score, result))
            continue
        if not check.ok:
            dropped += 1
            reasons[check.reason] = reasons.get(check.reason, 0) + 1
            continue
        if check.final_url and check.final_url != result.url:
            # Store the URL after redirects: that is the one that opens.
            result.url = check.final_url
        kept.append((score, result))

    if dropped:
        logger.info(
            "offer_search_results_unavailable",
            dropped=dropped,
            kept=len(kept),
            reasons=reasons,
        )
    return kept


def _clean_snippet(text: str | None) -> str:
    """Quita el encabezado que Tavily antepone al resumen.

    Tavily devuelve "Title: <titulo> | <portal>" y despues el texto de la
    pagina. En la tarjeta y en el correo ese encabezado solo confunde: la
    vacante ya tiene su titulo limpio y su empresa, y "<portal>" no es
    informacion de la oferta.
    """
    if not text:
        return ""
    lines = text.strip().split("\n", 1)
    head = lines[0].strip()
    rest = lines[1].strip() if len(lines) > 1 else ""
    if head.lower().startswith("title:"):
        head = head[len("Title:") :].strip()
        if "|" in head:
            head = head.rsplit("|", 1)[0].strip()
    return " ".join(part for part in (head, rest) if part).strip()[:400]


async def _get_user_and_profile(
    user_id: int, session_factory: async_sessionmaker[AsyncSession]
) -> tuple[User, Profile | None]:
    """Load the User and their primary Profile (owner match, RLS respected)."""
    async with session_factory() as session:
        await set_rls_user(session, user_id, "job_seeker")

        # Load user (offer_preferences lives here).
        user = await session.get(User, user_id)
        if user is None:
            return _null_user(user_id), None

        # Load profile: most recent one for this owner.
        # Mirrors match.py: profiles filtered by owner_user_id.
        result = await session.execute(
            select(Profile)
            .where(Profile.owner_user_id == user_id)
            .order_by(Profile.updated_at.desc())
            .limit(1)
        )
        profile = result.scalar_one_or_none()

        # Detach from session so callers can use the objects after the
        # session closes (safe because we only read JSONB/Vector columns
        # that are already loaded; no lazy relationships are accessed).
        session.expunge_all()

        return user, profile


def _as_text(value: Any) -> str:
    """Flatten a JSONB profile field into plain text.

    ``profile.experience`` is a JSONB column: the app stores it as
    ``{"items": [...]}`` (a dict), not as a string. Indexing a dict with a
    slice raises ``KeyError`` — which killed every production run of the
    pipeline at the query-refinement step. Serialising first keeps the
    prompt readable and the failure impossible.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _apply_filters(query: str, filters: dict[str, Any] | None) -> str:
    """Apply the user's stored offer filters to a search query.

    ``remote_only=True`` ENSURES the query carries "remote" (the LLM
    refines the query from the profile alone and drops it often, which is
    why on-site vacancies in India or Malaysia were reaching a candidate
    who only wanted remote work); ``remote_only=False`` drops it;
    ``location`` is appended. Applied to the refined query too — the LLM
    only sees the profile, so without this the filters would be lost on
    every production run.
    """
    filters = filters or {}
    remote_only = filters.get("remote_only")
    location = str(filters.get("location") or "").strip()

    if remote_only is False:
        query = query.replace(" remote", "", 1).replace("remote ", "", 1)
    elif remote_only and "remote" not in query.lower():
        query = f"{query} remote"
    if location and location.lower() not in query.lower():
        query = f"{query} {location}"
    return query


def _build_query(profile: Profile, filters: dict[str, Any] | None = None) -> str:
    """Build a Tavily query from the profile's skills and the user's filters.

    Extracts ``skills.items`` (list of strings) from the profile JSONB.
    Falls back to an empty list if the field is absent/malformed.

    ``filters`` are the user's stored offer filters (``remote_only`` and
    ``location``): they were persisted by the preferences endpoint but the
    query ignored them, so a user asking for on-site roles still got
    remote-only results.
    """
    skills_list: list[str] = []
    raw_skills = getattr(profile, "skills", None)
    if isinstance(raw_skills, dict):
        raw_items = raw_skills.get("items")
        if isinstance(raw_items, list):
            skills_list = [str(s) for s in raw_items if s]

    if skills_list:
        base = _SEARCH_QUERY_TEMPLATE.format(skills=" ".join(skills_list))
    else:
        base = "remote jobs for developers"

    return _apply_filters(base, filters)


async def _get_profile_embedding(
    profile: Profile,
    provider: LLMProvider,
    settings: Settings,
    user_id: int,
) -> list[float]:
    """Return the profile's embedding vector, re-embedding on-demand.

    Mirrors the on-demand re-embed logic in ``match.py``:
    - If ``embedding`` is NULL or ``embedding_model`` differs from
      ``settings.resolved_embedding_model``, re-embed the serialised
      profile text and return the new vector.
    - The updated ``embedding`` / ``embedding_model`` are NOT written
      back in this function (the cron pipeline is read-most); the
      caller can do so if needed.

    Returns:
        768-dim embedding vector as a plain ``list[float]``.
    """
    current_model = getattr(profile, "embedding_model", None)
    resolved = settings.resolved_embedding_model

    if profile.embedding is None or current_model != resolved:
        # Re-embed.
        payload = {
            "name": profile.name,
            "headline": profile.headline,
            "experience": profile.experience,
            "skills": profile.skills,
            "preferences": profile.preferences,
        }
        text_for_embed = json.dumps(payload, ensure_ascii=False, default=str)
        emb = await provider.generate_embedding(text_for_embed)
        logger.warning(
            "offer_search_profile_reembedded",
            user_id=user_id,
            embedding_model=emb.model,
        )
        return list(emb.vector)

    return list(profile.embedding)


async def _rank_results(
    raw_results: list[OfferSearchResult],
    profile_emb: list[float],
    provider: LLMProvider,
    min_score: int,
) -> list[tuple[int | None, OfferSearchResult]]:
    """Rank search results by cosine similarity to the profile embedding.

    Embeds every snippet, computes cosine similarity vs ``profile_emb``,
    discards results below ``min_score`` (score = round(similarity * 100)),
    and returns the surviving ``(score, result)`` pairs in descending score
    order — the score persists with the offer so the UI can show it.

    Falls back to the original list unranked (score ``None``) on any error
    (defensive).
    """
    if not raw_results:
        return []

    try:
        profile_vec = np.asarray(profile_emb, dtype=np.float64)
        if profile_vec.ndim != 1:
            return [(None, r) for r in raw_results]

        snippet_texts = [r.snippet or r.title for r in raw_results]

        # Embed all snippets in one shot.
        # For providers that lack batch embedding, sequential is fine
        # (snippet texts are short; overhead is acceptable).
        import inspect
        snippet_vectors: list[list[float]] = []
        for text in snippet_texts:
            result = provider.generate_embedding(text)
            # Support both sync (returns Embedding directly) and async
            # (returns awaitable) providers without using run_until_complete
            # inside an already-running loop.
            if inspect.iscoroutine(result):
                emb = await result
            else:
                emb = result
            snippet_vectors.append(list(emb.vector))

        if not snippet_vectors:
            return []

        snippet_arr = np.asarray(snippet_vectors, dtype=np.float64)

        # Cosine similarity: both vectors are L2-normalised in retrieval.py style.
        p_norm = profile_vec / (np.linalg.norm(profile_vec) + 1e-12)
        s_norm = snippet_arr / (np.linalg.norm(snippet_arr, axis=1, keepdims=True) + 1e-12)
        sims = s_norm @ p_norm

        scored: list[tuple[int, OfferSearchResult]] = []
        for i, sim in enumerate(sims):
            score = int(round(float(sim) * 100))
            if score >= min_score:
                scored.append((score, raw_results[i]))

        scored.sort(key=lambda x: x[0], reverse=True)
        return scored

    except Exception:
        # Degrade gracefully: if ranking fails, return all results unranked.
        return [(None, r) for r in raw_results]


async def _get_existing_urls(
    user_id: int, session_factory: async_sessionmaker[AsyncSession]
) -> set[str]:
    """Return the set of URLs already persisted for this user (RLS respected)."""
    async with session_factory() as session:
        await set_rls_user(session, user_id, "job_seeker")
        result = await session.execute(
            select(JobOffer.url).where(JobOffer.owner_user_id == user_id)
        )
        return {row[0] for row in result.fetchall() if row[0]}


async def _persist_offers(
    user_id: int,
    ranked: list[tuple[int | None, OfferSearchResult]],
    session_factory: async_sessionmaker[AsyncSession],
    search_query: str,
) -> int:
    """Persist new JobOffer rows (with their ranking score) and return the
    count inserted.

    Only rows with a company are saved: an offer nobody can attribute to a
    company is not one of the offers the product promises. The check is
    repeated here (not only upstream) because this is the last gate before
    the row reaches the database.
    """
    if not ranked:
        return 0

    guardadas = 0
    async with session_factory() as session:
        await set_rls_user(session, user_id, "job_seeker")
        for score, r in ranked:
            if not r.company:
                continue
            row = JobOffer(
                owner_user_id=user_id,
                title=r.title or "",
                company=r.company,
                url=r.url,
                snippet=_clean_snippet(r.snippet) or None,
                published_date=r.published_date or None,
                score=score,
                status="new",
                # La query que trajo el resultado: con dos mercados puede
                # ser distinta para cada oferta.
                search_query=r.search_query or search_query,
            )
            session.add(row)
            guardadas += 1
        await session.commit()
        return guardadas


async def _update_last_run_at(
    user_id: int,
    session_factory: async_sessionmaker[AsyncSession],
    prefs: OfferPrefs,
    now: datetime,
) -> None:
    """Write ``last_offer_run_at`` into the user's ``offer_preferences`` JSONB."""
    async with session_factory() as session:
        await set_rls_user(session, user_id, "job_seeker")
        user = await session.get(User, user_id)
        if user is None:
            return

        raw = user.offer_preferences
        if not isinstance(raw, dict):
            raw = {}

        # Copy before mutating. Mutating the loaded dict in place keeps the
        # very same reference SQLAlchemy compares against, so the flush
        # sees "no change" and never emits the UPDATE: the run marker
        # silently vanished and every sweep re-searched for every user.
        updated = dict(raw)
        updated["last_offer_run_at"] = now.isoformat()
        # Preserve the other preference fields exactly as they were.
        user.offer_preferences = updated
        await session.commit()


# ---------------------------------------------------------------------------
# LLM helper functions
# ---------------------------------------------------------------------------


async def _refine_query_with_llm(
    llm_provider: LLMProvider,
    profile: Profile,
) -> tuple[str, str]:
    """Refine the search query using LLM based on profile skills/experience.

    Returns a pair ``(query_en, query_es)``: the candidate's market is
    global (English) and also Latin American (Spanish), and a single query
    in one language misses half of it. The two are searched together and
    the results merged.

    Falls back to the template-based query on any error.
    """
    import inspect

    skills_list: list[str] = []
    raw_skills = getattr(profile, "skills", None)
    if isinstance(raw_skills, dict):
        raw_items = raw_skills.get("items")
        if isinstance(raw_items, list):
            skills_list = [str(s) for s in raw_items if s]

    experience_text = _as_text(getattr(profile, "experience", None))

    user_prompt = _QUERY_REFINEMENT_USER_TEMPLATE.format(
        skills=", ".join(skills_list) if skills_list else "No skills listed",
        experience=experience_text[:500] if experience_text else "No experience listed",
    )

    try:
        result = llm_provider.generate_structured(
            system_prompt=_QUERY_REFINEMENT_SYSTEM,
            user_prompt=user_prompt,
            output_schema={"query_en": str, "query_es": str},
        )
        # Support both sync and async providers
        if inspect.iscoroutine(result):
            structured = await result
        else:
            structured = result

        if isinstance(structured, dict):
            query_en = structured.get("query_en")
            query_es = structured.get("query_es")
            # Compatibilidad: un proveedor puede devolver el formato viejo
            # (una sola query) y esa query vale para los dos idiomas.
            if not query_en and not query_es:
                legacy = structured.get("query")
                if isinstance(legacy, str) and legacy.strip():
                    query_en = legacy.strip()
                    query_es = legacy.strip()
            en = query_en.strip() if isinstance(query_en, str) else ""
            es = query_es.strip() if isinstance(query_es, str) else ""
            if en or es:
                return (en or es, es or en)
    except Exception as e:
        logger.warning(
            "offer_search_query_refine_failed",
            error=str(e),
        )

    # Fallback: use template query
    if skills_list:
        base = _SEARCH_QUERY_TEMPLATE.format(skills=" ".join(skills_list[:5]))
    else:
        base = "remote jobs for developers"
    return (base, base)


async def _classify_results_with_llm(
    llm_provider: LLMProvider,
    results: list[OfferSearchResult],
) -> list[OfferSearchResult]:
    """Classify search results keeping only the vacancies a COMPANY publishes.

    The LLM answers with ``{"results": [{"index": 0, "company": "Acme Corp",
    "title": "Senior Backend Engineer"}]}``: it decides which results are
    company-published vacancies and says which company publishes each one.

    A result the LLM keeps but without an identifiable company is dropped
    here: that is the case of a person's post, and the product rule is that
    offers come from companies that publish jobs.

    If the response does not come in this shape (provider error, another
    format) the results are returned untouched and the next step completes
    what it can with the heuristics — so a Groq outage never empties the list.
    """
    import inspect

    if not results:
        return results

    # Build result descriptions for the LLM
    result_descriptions = []
    for i, r in enumerate(results):
        desc = (
            f"[{i}] Título: {r.title}\nURL: {r.url}\nSnippet: {(r.snippet or '')[:300]}"
        )
        # El texto de la pagina es lo que distingue una vacante de una
        # publicacion: con solo el snippet, un post de LinkedIn que copia
        # la descripcion del puesto se cuela como si fuera una oferta.
        raw = (r.raw_content or "").strip()
        if raw:
            desc += f"\nContenido de la página: {raw[:900]}"
        result_descriptions.append(desc)

    user_prompt = _CLASSIFY_RESULTS_USER_TEMPLATE.format(
        results="\n\n".join(result_descriptions)
    )

    try:
        result = llm_provider.generate_structured(
            system_prompt=_CLASSIFY_RESULTS_SYSTEM,
            user_prompt=user_prompt,
            output_schema={"results": list},
        )
        # Support both sync and async providers
        if inspect.iscoroutine(result):
            structured = await result
        else:
            structured = result

        if isinstance(structured, dict) and isinstance(structured.get("results"), list):
            kept: list[OfferSearchResult] = []
            for entry in structured["results"]:
                if not isinstance(entry, dict):
                    continue
                idx = _as_index(entry.get("index"))
                if idx is None or not (0 <= idx < len(results)):
                    continue
                company = _clean_company(entry.get("company"))
                if not company:
                    # Sin empresa identificable esto no es una oferta de
                    # empresa: se descarta.
                    continue
                r = results[idx]
                r.company = company
                title = entry.get("title")
                if isinstance(title, str) and title.strip():
                    r.title = title.strip()[:500]
                kept.append(r)
            return kept
    except Exception as e:
        logger.warning(
            "offer_search_classify_failed",
            error=str(e),
        )

    # Fallback: se devuelven todos los resultados y son las heurísticas del
    # paso siguiente las que atribuyen la empresa.
    return results


def _as_index(value: Any) -> int | None:
    """Convierte el índice que devuelve el LLM en un int (None si no lo es)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


# ---------------------------------------------------------------------------
# Fallback
# ---------------------------------------------------------------------------


def _null_user(user_id: int) -> User:
    """Return a minimal User stub for the "no row" path."""
    return User(
        id=user_id,
        email="",
        role="job_seeker",
        full_name="",
        password_hash="",
        offer_preferences=None,
    )


# ---------------------------------------------------------------------------
# Step 10 helpers — digest por email
# ---------------------------------------------------------------------------

# Cada cuanto puede llegar un digest segun la preferencia del usuario.
_DIGEST_INTERVAL_H = {"daily": 24, "weekly": 168}


def _parse_timestamp(value: Any) -> datetime | None:
    """Parse an ISO timestamp stored in JSONB; ``None`` if absent/invalid."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


async def _fetch_offers_created_since(
    user_id: int,
    session_factory: async_sessionmaker[AsyncSession],
    since: datetime,
) -> list[JobOffer]:
    """Offers of this user persisted at/after ``since`` (newest first)."""
    async with session_factory() as session:
        await set_rls_user(session, user_id, "job_seeker")
        result = await session.execute(
            select(JobOffer)
            .where(JobOffer.owner_user_id == user_id)
            .where(JobOffer.created_at >= since)
            .order_by(JobOffer.created_at.desc())
        )
        rows = list(result.scalars().all())
        session.expunge_all()
        return rows


async def _update_last_email_at(
    user_id: int,
    session_factory: async_sessionmaker[AsyncSession],
    now: datetime,
) -> None:
    """Record when the last digest was sent (in ``offer_preferences``)."""
    async with session_factory() as session:
        await set_rls_user(session, user_id, "job_seeker")
        user = await session.get(User, user_id)
        if user is None:
            return
        raw = user.offer_preferences
        if not isinstance(raw, dict):
            raw = {}

        # Copy before mutating: mutating the loaded dict in place makes the
        # flush see "no change" and the marker is never written.
        updated = dict(raw)
        updated["last_offer_email_at"] = now.isoformat()
        user.offer_preferences = updated
        await session.commit()


async def _maybe_send_digest(
    *,
    user: User,
    prefs: OfferPrefs,
    session_factory: async_sessionmaker[AsyncSession],
    now: datetime,
) -> bool:
    """Send the offer digest when the user's preference asks for it.

    Honours ``email_frequency`` (``daily`` / ``weekly``; ``none`` disables
    it) and the ``last_offer_email_at`` marker, so a user gets at most one
    digest per window. Never raises: a broken mailbox must not break the
    cron.
    """
    frequency = prefs.email_frequency
    if frequency not in _DIGEST_INTERVAL_H:
        return False

    raw = user.offer_preferences if isinstance(user.offer_preferences, dict) else {}
    last_sent = _parse_timestamp(raw.get("last_offer_email_at"))
    interval = timedelta(hours=_DIGEST_INTERVAL_H[frequency])
    if last_sent is not None and now - last_sent < interval:
        logger.info("offer_digest_skipped", user_id=user.id, reason="not_due")
        return False

    offers = await _fetch_offers_created_since(user.id, session_factory, now)
    if not offers:
        return False

    from app.services.offer_email import send_offer_summary

    # top_n llega validado (1..20) por la API; el max(1, ...) protege
    # contra un 0 escrito a mano en la base de datos.
    limit = max(1, prefs.top_n)
    payload = [
        {
            "title": o.title or "",
            "company": o.company or "",
            "url": o.url,
            "snippet": o.snippet or "",
            # La columna guarda el score 0-100; el email lo formatea como
            # porcentaje, asi que aqui va normalizado 0-1.
            "score": (o.score or 0) / 100,
        }
        for o in offers[:limit]
    ]

    sent = await send_offer_summary(
        email_to=user.email,
        offers=payload,
        frequency=frequency,
    )
    if sent:
        await _update_last_email_at(user.id, session_factory, now)
        logger.info(
            "offer_digest_sent",
            user_id=user.id,
            offers=len(payload),
            frequency=frequency,
        )
    else:
        logger.warning("offer_digest_failed", user_id=user.id, reason="provider")
    return sent
