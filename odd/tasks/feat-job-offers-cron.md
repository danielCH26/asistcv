# Feature: Cron de ofertas de empleo (#55) — v2.0 slice 1

## Decisión de diseño principal

**Lazy catch-up cron** en lugar de APScheduler puro: Render free DUERME tras 15 min de inactividad — un scheduler in-process muere con el sleep y un cron de 24h jamás dispararía. El diseño que sobrevive: al despertar la app (lifespan startup) y en cada actividad del usuario, si el `last_offer_run_at` del usuario es más viejo que su frecuencia configurada, corre el job ahora. Sin dependencia nueva, sin pings externos. APScheduler entra recién con múltiples instancias (pagar Render).

## Specs

> **S1**: Migración `027`: tabla `job_offers` (id, owner_user_id FK users, title, company, url, snippet, published_date, score, status: new|archived, search_query, created_at) **con RLS habilitado desde el día uno** (patrón 023: enable RLS + policy owner_user_id = current). Columna JSONB `offer_preferences` en `users` (frequency_hours default 24, top_n default 5, filters: remote/location/salary).

> **S2**: Tavily search client en el backend (puerto del patrón del MCP adapter `search_client.py`: Tavily POST con api_key en body, taxonomía de errores tipada SearchError/SearchAuthError/SearchRateLimitError, published_date str|None).

> **S3**: Worker `run_offer_search(user)`: lee perfil + preferencias → construye query de búsqueda (template con skills del perfil; LLM opcional después) → Tavily → rankea contra el perfil (embedding Gemini del snippet + cosine vs perfil — reusa el pipeline) → persiste nuevas ofertas (dedupe por URL) → actualiza `last_offer_run_at`. Logs estructurados por corrida.

> **S4**: Endpoints: `POST /v1/job-offers/run` (dispara manualmente el job del usuario — el catch-up automático lo llama también), `GET /v1/job-offers` (lista paginada con filtro status), `POST /v1/job-offers/{id}/archive`. Preferencias: `PUT /v1/me/offer-preferences`.

> **S5**: Catch-up automático en el lifespan startup: para usuarios activos con preferencias y `last_offer_run_at` stale → encola el job. Fire-and-forget con timeout; nunca bloquea el startup.

> **S6**: Email resumen (Resend, el servicio existe): formato resumen con top N ofertas nuevas. Configurable daily/weekly via preferencias (email_frequency: none|daily|weekly).

> **S7**: UI mínima en frontend: sección "Ofertas para vos" en /profile (o página propia /job-offers): lista con title/company/score/link out/archive.

> **S8**: Tests: unitarios del client (httpx mock), del worker (dedupe, ranking, stale logic), de endpoints (auth + RLS), migración 027. CI verde.

## Fuera de alcance de este slice

- LLM para refinar queries (el template con skills basta para v1)
- JD bookmarks (no existen en el schema; el perfil + preferencias bastan)
- Integración directa con job boards (LinkedIn/Indeed TOS — Tavily genérico primero)
- Config de rango salarial (el JSONB filters lo permite después)

## Criterio de aceptación (del issue, mapeado a este slice)

- [ ] Usuario activa el cron desde /profile con preferencias (S4/S7)
- [ ] El job corre on catch-up y persiste ofertas nuevas en job_offers (S3/S5)
- [ ] Endpoint /v1/job-offers lista con paginación (S4)
- [ ] Email resumen (S6)
- [ ] UI básica (S7)
- [ ] Tests de integración del job (S8)
- [ ] Logs estructurados por corrida (S3)

## Tasks

> **T1**: Migración 027 (job_offers + RLS + offer_preferences JSONB) + models.py

> **T2**: Tavily client backend (test-first, httpx mock)

> **T3**: Worker run_offer_search (test-first: dedupe, stale, ranking)

> **T4**: Endpoints job-offers + preferencias

> **T5**: Catch-up en lifespan startup

> **T6**: Email resumen (Resend)

> **T7**: UI mínima frontend

> **T8**: ✅ PR #107 mergeada (4f24d0b) — CI 7/7 verde (backend 4m49s). Issue #55 CLOSED. Fix de reversibilidad: el downgrade de 027 dropea la tabla (preservarla rompía el ciclo reversible de 002).

## Log

- L1: Usuario eligió #55 ("Cron de ofertas") como próximo trabajo — "es un sprint, no un parche", se planifica por slices
- L2: web_search (#59) ya existe en el MCP adapter con Tavily; el backend necesita su propio client (misma API, otra base/autenticación pattern documentado)
- L3: Tavily free tier ~1000 créditos/mes sin tarjeta — 1 crédito por búsqueda; un usuario a 24h = ~30/mes
- L5: QA en prod del cron completo (2026-10-09/18): migración 027 aplicada, endpoints 200, catch-up automático CORRIÓ solo al reiniciar el backend (validación del diseño lazy en prod), run manual forzado con #111 (found:10, new_offers:10 persistidas), dedupe por URL verificado
- L6: Fix de QA: las ofertas persistían con score NULL (_rank_results computaba el score pero lo dropeaba al devolver) — PR #112 mergeada (28e4a5e): los pares (score, resultado) fluyen hasta la persistencia; el fallback degradado persiste score=None visiblemente. Las 10 ofertas previas quedaron con score NULL (datos viejos); las nuevas traen score
- L7: Limitación conocida del enfoque genérico (Tavily web search): los resultados son PÁGINAS de portales (remote.co, LinkedIn search, Reddit), no ofertas individuales — el issue lo anticipaba ("adapter por board si el genérico no es suficiente"). Slice 2: query refinada con LLM o adapters por board

## Slice 2: calidad de resultados (2026-10)

- L8: El QA en prod mostró la limitación del enfoque genérico: Tavily devuelve PÁGINAS de portales (remote.co, LinkedIn search, Reddit), no ofertas individuales. El score de ranking las dejó pasar (cosine alto por keywords remotas).
- L9: Tavily soporta include_domains — restringir a job boards es el fix más barato y determinista.

> **T9**: Calidad de búsqueda en el worker: (a) include_domains con job boards desde settings (OFFER_SEARCH_INCLUDE_DOMAINS, default linkedin.com/jobs, indeed.com, computrabajo.com.co, occtalent.com), (b) LLM refina la query desde los skills del perfil (Groq, detrás de OFFER_SEARCH_LLM_QUERY default true si hay groq), (c) clasificación LLM de resultados (descarta lo que no sea oferta individual). Test-first con mocks.

> **T10**: UI: selects de ubicación/remoto y rango salarial en las preferencias (el JSONB filters ya existe).

> **T11**: Suite + PR.
- L10: Slice 2 COMPLETO — PR #114 mergeada (CI 7/7): include_domains (job boards), query refinada con LLM (Groq, prompt sin inventar skills, fallback al template), clasificación LLM de resultados (descarta portales/artículos/reddit, fallback keep-all), LLMProvider.generate_structured (Groq lo implementa, Gemini/HF stub), filtros estructurados en preferencias (remote_only/location/salary_min con 422 matrix) + UI Modalidad/Ubicación/Salario. 3 settings nuevos documentados en .env.example.

## Slice 3: las ofertas las publica una empresa (2026-12)

- L11: El usuario pidió que las ofertas no fueran "de personas" sino "de empresas que publican empleos". El problema era doble: (a) los prompts pedían "ofertas de empleo individuales" y el clasificador conservaba posts de personas (LinkedIn personal, foros); (b) `job_offers.company` nunca se rellenaba — la columna existía desde la migración 027 pero `_persist_offers` no la escribía, así que la tarjeta solo mostraba el `title` crudo (donde a veces estaba el nombre de una persona) y el digest por email salía con la empresa en blanco.
- L12: El clasificador ahora devuelve `{"results": [{"index", "company", "title"}]}`: decide qué resultados son vacantes publicadas por una empresa, extrae el nombre de la empresa y normaliza el puesto. El contrato viejo (`keep_indices`) ya no se produce; si la respuesta no viene en la forma nueva, se cae al respaldo y las heurísticas del módulo completan la atribución (para que una caída de Groq no vacíe la lista).
- L13: Regla dura: una oferta sin empresa atribuible NO se guarda (ni en `job_offers` ni en el email). Es exactamente el caso de los posts de personas. El respaldo (heurísticas) reconoce "Cargo at Empresa", "Cargo, Empresa", "Empresa - Cargo", "Empresa está contratando Cargo", el slug de los tableros de ATS (jobs.lever.co/wizeline → Wizeline) y descarta URLs de perfiles personales (linkedin.com/in, /posts) y rótulos anónimos ("Empresa confidencial").
- L14: `OFFER_SEARCH_INCLUDE_DOMAINS` pone primero los tableros donde la empresa publica su propia vacante (Greenhouse, Lever, Ashby, Workable) y después los portales. Con el LLM disponible es lo que decide la atribución; los dominios solodirigen la búsqueda.

## Slice 4: por qué el correo no llegaba (2026-12-15)

- L15: El digest de ofertas se enviaba bien (Brevo respondía 201, `offer_digest_sent` en el log, `last_offer_email_at` guardado) y sin embargo el correo no aparecía. Medido con mail-tester.com sobre una réplica exacta del digest: **SPF pasa, DKIM pasa, DMARC no existe en el dominio de envío, la IP de salida está en 1 lista negra y el score de spam es 4.6/10** → Gmail lo manda a spam o lo filtra. La causa no es el código ni el destinatario (`users.email` del owner es correcto): es que Brevo reescribe el `From` al dominio compartido de la cuenta (`<cuenta>@<id>.brevosend.com`) y deja `EMAIL_FROM` como `Reply-To`. Nadie más puede autenticarse en `gmail.com`, así que el mensaje nunca puede quedar validado mientras el remitente sea una dirección de Gmail.
- L16: Consecuencia: **un 2xx del proveedor no es "entregado"**, solo "aceptado". El log `email_sent` ahora incluye el `message_id` para rastrear una entrega concreta, y el digest manda alternativa en texto plano (SpamAssassin: `MIME_HTML_ONLY`) con HTML válido. El score sube de 4.6 a 4.7 — la diferencia real la hace un dominio propio autenticado (SPF + DKIM + DMARC), no el cuerpo del correo.

## Slice 5: el enlace tiene que abrir la vacante (2026-12-15)

- L17: El usuario avisó de que las ofertas no le eran útiles: al abrir el enlace le aparecía `linkedin.com/jobs/` en vez de la vacante. El QA lo cuantificó sobre las 24 ofertas de los dos días anteriores: medida **secuencialmente** (2 s entre peticiones), **solo 4 de 24** enlaces abrían una vacante. Las causas, medidas: (a) los portales (LinkedIn, Indeed) responden a clientes anónimos con un muro anti-bot — LinkedIn devuelve un `meta refresh` a su portada o un 404, Indeed un `403` con "Security Check"; (b) los tableros (Lever, Greenhouse) responden `404` cuando la vacante ya se cerró — el posting de Oowlish, encontrado el 14/12 y vivo ese día, ya no lo estaba al día siguiente. Ojo: una primera medición en ráfaga dio 0/24 porque el propio barrido se trippedó con el rate limit de los portales; por eso la regla final distingue "muerto" (404/410, aviso de posición cerrada, rebote a la portada) de "no verificable" (403/429/5xx, error de red), que **no** descarta la oferta.
- L18: Fix: `app/services/offer_availability.py` comprueba cada enlace candidato antes de guardarlo (una petición HTTP, sin créditos de búsqueda) y descarta los que no abren una vacante viva. Se guarda además la URL final tras las redirecciones. El worker lo aplica entre el ranking y la deduplicación (`_keep_available`), así que un enlace muerto nunca llega a `job_offers` ni al correo. Para los portales se exige además que la página **muestre** la vacante (el muro anti-bot responde 200 sin contenido), porque si no el mismo enlace pasa o se cae según el rate limit del portal en ese momento. Se puede apagar con `OFFER_SEARCH_VERIFY_LINKS=false`.
- L19: Consecuencia de volumen: el filtro deja pasar menos ofertas (los portales no se pueden leer sin sesión). Es el mismo criterio que ya pidió el usuario —filtro estricto, "solo vacantes verificables"— y el que hace que un aviso sea accionable en vez de una pantalla de resultados.

