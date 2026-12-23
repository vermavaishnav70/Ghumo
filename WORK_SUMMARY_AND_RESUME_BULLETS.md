---
name: ghumo-resume
description: Use for Ghumo/Wanderlust resume matching, agentic travel planning, LangGraph, tool orchestration, backend guardrails, full-stack AI, and evaluation work.
---

# Ghumo / Wanderlust — Resume Knowledge

**Provides:** Resume-ready bullets, architecture evidence, test and evaluation results, and technical interview material for the agentic trip planning platform.

**Relevant roles:** Agentic AI Engineer, LLM Engineer, Backend/Platform Engineer, Full-Stack AI Engineer.

# Wanderlust / Ghumo — Engineering Work Summary, Evals & Resume Bullet Bank

> **Project:** Wanderlust (UI: *Ghumo*) — Guardrailed Agentic AI Trip Planning & Booking-Assistance Platform  
> **Stack:** Python 3.13 · FastAPI · LangGraph · LangChain · Pydantic v2 · Google Gemini (`gemini-3.5-flash-lite` / `gemini-4-hydrogen`) · Groq (`openai/gpt-oss-120b`) · Upstash Redis (REST) · Duffel API (Test Mode) · Tavily · Open-Meteo · OpenStreetMap Overpass & Nominatim · MapLibre GL + Carto Basemaps · Wikipedia/Wikimedia/Unsplash/Pexels/Openverse Media Pipeline · Frankfurter FX · Supabase (PostgreSQL, Auth, RLS) · React 18 · Vite · React Router · pytest  
> **Deployment:** Vercel (Frontend SPA) · Railway (Primary Backend) + Render (Automatic 5xx/Timeout Failover) · Upstash Redis (Shared Cache) · Supabase (Auth & DB)

---

## 1. End-to-End Architecture & Work Completed

We evolved a single-prompt itinerary generator into a **10-node, guardrailed LangGraph agentic workflow** organized into **5 FastAPI domain modules** (**31 REST/SSE endpoints**), backed by **4-layer defense-in-depth safety controls**, **live Duffel/OSM/Nominatim/FX/weather/photo integrations**, **tiered LLM routing + prompt caching**, **distributed Upstash Redis caching**, **Railway → Render frontend failover**, **append-only versioned Supabase persistence**, a **pure-white scrapbook 4-tab workspace (`Explore ↔ Chat ↔ Itinerary ↔ Bookings`) with a 2D pan/zoom moodboard canvas & MapLibre route maps**, and a **96-test pytest + 2-tier offline/live LLM-as-a-Judge eval harness**.

### System Pipeline (10-Node LangGraph + HITL Gate)

```mermaid
flowchart TD
    U([User / React UI\nRailway Primary -> Render Failover]) --> G1[1. Input Guard\nPII Redaction · Injection Screen · Scope Check]
    G1 -- Blocked 400 --> ERR([Structured Error Envelope])
    G1 -- Clean + Tool Budget Init --> G2[2. Planning Node\nTiered ModelRouter · Static-First Prompt Cache · Gemini -> Groq]
    G2 -- All Providers Failed 502 --> ERR
    G2 --> G3[3. Parallel Research Node\nDuffel Flights · Stays · Transit · Open-Meteo · Tavily · Live FX]
    G3 --> G4[4. Quarantine Extractor Node\nHTML/Script Strip · SSRF Block · Fast-Tier Fact Extraction]
    G4 --> G5[5. Evaluation Node\nFit Scoring · Ranking · Local-Currency Cost Breakdown]
    G5 --> G6[6. Validation Node\nDuffel Offer Refresh · Price Drift Check · Policy Flags]
    G6 -- Price Drift / Expired Offer <= 2 Loops --> G5
    G6 --> G7[7. Review & 8. Output Guard\nTrust Downgrade · URL Grounding · PII & Math Check]
    G7 --> G8{9. LangGraph interrupt HITL Gate\nOption Reselection · Idempotency Check}
    G8 -- Swap Options --> G5
    G8 -- Explicit Approval Command resume --> G10[10. Booking Assist Node\nDuffel Test Order or Guided Provider Handoff]
```

---

### Core Architecture & Implemented Capabilities

#### 1. 10-Node LangGraph Workflow & Real HITL Checkpoint (`agent_graph.py`, `checkpointer.py`)
- **Graph Topology:** `input_guard → planning → research → quarantine_extract → evaluation → validation → review → output_guard → booking_gate → booking_assist`, with conditional abort edges, a bounded price-drift re-evaluation loop (`max_validation_loops=2`), and SSE progress streaming (`POST /api/trips/plan/stream`).
- **Real LangGraph `interrupt()` + `Command(resume=...)`:** Persists thread state via `SqliteCheckpointSaver`, pauses execution at `booking_gate` until explicit user approval, and resumes cleanly on `POST /api/trips/approve-booking` (or runs guided handoff / Duffel sandbox test orders).

#### 2. 4-Layer Defense-in-Depth Guardrails (`guardrails.py`)
- **Layer 1 — Input Guard:** Pre-LLM PII redaction (emails, phone numbers, Luhn-checked payment cards, SSNs, passports), prompt-injection & jailbreak screening (HTTP `400` before any LLM call), travel-scope enforcement, and zero-width Unicode stripping across `/explore`, `/intake`, `/plan`, `/edit`, `/select-options`, and `/approve-booking`.
- **Layer 2 — Tool Guard:** Per-node `TOOL_ALLOWLIST` isolation (read-only `research` cannot call `booking` tools), `ToolCallBudget` (`MAX_TAVILY_CALLS_PER_TRIP=6`, `MAX_TOOL_CALLS_PER_TRIP=12`), SSRF/scheme blocking (`is_safe_public_https_url`), and `sanitize_untrusted_web_content` quarantine before `quarantine_extract`.
- **Layer 3 — Output Guard (`run_output_guard`):** Enforces a 3-tier trust taxonomy (`VERIFIED` / `ESTIMATED` / `HANDOFF`), downgrades unverified claims lacking structured API timestamps, blocks ungrounded/malicious URLs, scrubs false booking confirmations and leaked PII, and deterministically verifies cost-ledger math.
- **Layer 4 — Action Guard:** Rejects tampered/non-existent option IDs (`400`), checks Duffel offer staleness before confirmation (`409` on expired offers), and prevents duplicate approval submissions via `BookingIdempotencyGuard` (SHA-256 / client idempotency keys).

#### 3. Tiered Model Routing, Prompt Caching & Distributed Upstash Redis Cache (`providers/router.py`, `prompts/registry.py`, `cache.py`)
- **Task & Complexity Model Routing (`ModelRouter`):** Routes lightweight tasks (`intake`, `explore`, `quarantine_extract`) to `fast` (`gemini-3.5-flash-lite` → `openai/gpt-oss-120b`), standard planning/edits to `standard`, and long/multi-preference trips (`>= 6` days or `>= 3` preferences) to `pro` (`gemini-4-hydrogen`), tracking token usage and `cached_input_tokens`.
- **Static-First Prompt Caching & Registry:** Versioned prompt registry (`v1.0.0@<hash>`) places immutable instructions and JSON schemas before dynamic request data, enforces strict regional/distance day grouping (`15–25 km` / `≤ 35 min` transit per day, eliminating North↔South backtracking and raising live Goa LLM-as-a-Judge score from `3.7` to `4.7/5.0`), and strips volatile fields (`fetched_at`, `guardrail_report`) from edit prompts for maximum prefix cache hits.
- **Upstash Redis REST + Fail-Open `TTLCache`:** Supports **Upstash Redis REST** (zero extra Python dependencies via `httpx`, prefix-scoped keys `wanderlust:*`, prefix-safe `SCAN`+`DEL` clears), **SQLite**, and **in-memory** storage—with a bounded local mirror and 30s circuit breaker so Redis outages never break requests, plus live cache telemetry exposed at `GET /health`.

#### 4. Live External Integrations, Currency Priority & Multi-Cloud Failover
- **Travel & Geospatial APIs:** **Duffel Flight Offers API** (live sandbox search, offer refresh, and test orders), **Open-Meteo** (geocoding, multi-day forecasts, and ambient Explore weather), **OpenStreetMap Overpass** (real local POIs & stays), and **Tavily** (TTL-cached web search).
- **Local-Currency Auto-Detection & Resilient FX:** Resolves display currency via priority `prompt explicit → departure city / IATA hub → browser locale timezone/language → destination → USD`, queries **Frankfurter** → **open.er-api.com** with an indicative USD FX fallback (`INDICATIVE_USD_FX_RATES`) so trips never silently revert to `$`, and provides an instant **Local | USD ($)** toggle across Itinerary, Bookings, and Timeline cards.
- **Railway Primary + Render Automatic Failover (`src/utils/apiService.js`):** Frontend `apiFetch` tries `VITE_API_BASE_URL` (Railway) first on every request and automatically fails over to `VITE_API_FALLBACK_URL` (Render) only on network errors, timeouts, or `5xx` responses (preserving `4xx` auth/validation errors).

#### 5. Domain-Driven FastAPI Backend & Pure-White Scrapbook 4-Tab Workspace (`backend/app/domains/`, `src/components/PlannerWorkspace/`)
- **5 Clean Backend Domains (31 Endpoints):** `explore` (`/ambient-weather`, `/explore`, `/planner/photo`, `/planner/geocode`), `chat` (`/intake`, `/plan`, `/plan/stream`, `/edit`, `/feedback`, `/feedback/summary`, `/providers`, `/weather`), `booking` (`/select-options`, `/approve-booking`), `journals` (`/journals`, `/saved-places` CRUD), and `itineraries` (7 CRUD & append-only versioning endpoints + `/planner/itinerary/agent` & `/planner/ask`).
- **4-Tab Pure-White Scrapbook Shell (`Explore | Chat | Itinerary | Bookings`):** Clean `#FFFFFF` workspace with live Itinerary badge (`data-nav-tab="itinerary"`), flying-heart thumbnail animation (`<SavedIsland />`), cloud journal drawer, and Supabase RLS persistence (`itineraries`, `itinerary_versions`, `itinerary_messages`, `planner_journals` with `board_items`/`dates`, `saved_places`, `trip_feedback`).

#### 6. Horizontal Scrapbook Explore Moodboard (`ExploreView.jsx`, `ScrapbookPrimitives.jsx`, `RouteMapSpread.jsx`, `DatePickerSpread.jsx`)
- **Horizontal Moodboard Strip:** Sideways-scrolling editorial canvas translating vertical mouse wheel to horizontal scroll (`wheel` + Left/Right arrow spread stepping) and auto-scrolling to newly appended spreads (`[...spreads, spread]`).
- **Modular Visual Spreads:** Full-bleed Hero cover photo with handwritten pen note, tilted polaroid place checklists with hand-drawn SVG amber highlights (`MarkedText`) and `Caveat` margin notes (`HandNote`), interactive `DatePickerSpread` (conditionally rendered when `!dates` or date-focused queries, with proper year-rollover calendar range selection), editorial Stays spread, and a live-synced Itinerary Preview Stack.
- **Interactive Route Maps (`RouteMapSpread.jsx`):** Powered by **MapLibre GL** over **Carto Positron GL** vector tiles (with `VITE_CARTO_API_KEY` and automatic fallback to Carto raster tiles), calling `POST /api/planner/geocode` to render coral numbered pins, a dotted pencil route GeoJSON line, and estimated walk/transit legs.
- **Explore Non-Destination Guardrail (`GeneralAnswerPopup`):** Prevents hallucinating fake destinations on non-travel/tech/gibberish queries (e.g. `"cache"`), returning `response_mode: "general_answer"` in a frosted floating popup with clickable travel starter chips without polluting the moodboard.

#### 7. 2D Pan/Zoom Itinerary Moodboard Canvas & Ask Panel (`ItineraryView.jsx`, `boardCamera.js`, `boardArrange.js`, `AskPanel.jsx`)
- **Custom 60Hz/120Hz Pan/Zoom Camera (`boardCamera.js`):** Delta-time normalized `requestAnimationFrame` exponential easing writing `translate3d(x, y, 0) scale(z)` directly to DOM, supporting regular-wheel pan, trackpad pinch / Cmd-wheel pointer-anchored zoom, empty-canvas drag pan, and a zoom HUD (`-`, `100%`, `+`, `Fit`).
- **Deterministic Masonry & Drag-and-Drop (`boardArrange.js`):** Groups items into `Planned hotels` (recommended first), `Day 1..N`, and `Favourites` + `"Make a plan"` CTA tile; supports dragging cards across days, `+ New Day`, and dropping draggable polaroids from the frosted-glass `AskPanel` (`application/x-planner-item`).
- **Smart Intent-Routing Prompt Dock:** Routes mutation/reshape prompts (`group`, `plan`, `move`, `slow`, `add`) to `POST /api/planner/itinerary/agent` and open travel questions (`where`, `best`, `coffee`, `?`) to `POST /api/planner/ask`.

#### 8. 3-Way State Sync, Currency-Based Budget Slider, Separate Bookings View & Auth Resilience
- **3-Way Live Sync (`Explore ↔ Chat ↔ Itinerary`):** Unified `boardItems`, `spreads`, `messages`, `activeDestination`, `dates`, and `budgetAmount`/`budgetCurrency` state in `PlannerWorkspace/index.jsx`; hearting anywhere updates all views immediately, switching from Chat to Explore auto-triggers a `"Carry on from our chat..."` spread with `chatContext`, and Chat intake receives live `board_items`, `dates`, and `explore_prompts`.
- **Currency-Based Budget Range Slider (`currency.js`, `ChatView.jsx`, `BookingsView.jsx`):** Interactive scrapbook `<input type="range">` synced across Chat (including budget clarification cards) and Bookings with a currency selector (`USD`, `INR`, `EUR`, `GBP`, `JPY`, `AUD`, `CAD`, `SGD`, `AED`), live FX conversion (using `fx_rate_from_usd` or fallback rates), dynamic tier badges (`Backpacker` → `Balanced` → `Comfort` → `Luxury`), and calibrated INR bounds (`₹10,000 – ₹5,00,000` in `₹2,000` steps with `en-IN` grouping).
- **Separate Pure-White Scrapbook Bookings View (`BookingsView.jsx`, `AgenticBookingHub/style.css`):** Houses the full `AgenticBookingHub` flight/stay/transit/Duffel approval flow on `/bookings` & `/planner/bookings` in the pure-white scrapbook palette, with a Trip Summary strip, 3-step editorial empty folio, and direct `Open Itinerary Board →` navigation routing straight to `/itinerary` without firing unintended LLM calls.
- **End-to-End Supabase Auth Resilience (`supabaseClient.js`, `AuthContext.jsx`, `apiService.js`, `backend/app/services/auth.py`):** Frontend uses a deduplicated single-flight `refreshSupabaseSession()` on bootstrap, tab focus (`visibilitychange`), pre-request expiry check, and automatic single-retry on `401` (only signing out if refresh genuinely fails); backend reuses a single Supabase client with a 45s short-TTL token cache, retries transient network errors once, and returns `503` instead of false `401 "session expired"` on auth-service outages.

#### 9. Multi-Provider Photo Resolver, Bounded Nominatim Geocoding & Haversine Board Clustering (`photo_service.py`, `geocode_service.py`, `board_agent.py`)
- **Destination-Scoped Photo Resolver (`GET /api/planner/photo`):** Async TTL-cached pipeline (`Wikipedia → Wikimedia → Unsplash → Pexels → Openverse` for `named` places; `Unsplash → Pexels → Wikimedia → Openverse → Wikipedia` for `scene` shots) that enforces destination context, rejects SVGs/GIFs/flags/maps/logos/portraits/tiny thumbnails, and verifies Wikipedia title+extract overlap before falling through to Unsplash.
- **Bounded Nominatim Geocoder (`POST /api/planner/geocode`):** 1 req/sec politeness-locked geocoder with ~60km city viewbox anchoring (with Open-Meteo fallback), compound-landmark splitting, and in-memory + disk caching.
- **Geographic Distance-Based Day Grouping (`POST /api/planner/itinerary/agent`):** Geocodes board stops and clusters nearby places into days via haversine distance (farthest-point seeding, balanced capacity, centroid refinement, and nearest-neighbor daily route ordering) for both LLM-guided and deterministic fallback planning.

---

## 2. Evals & Automated Verification Framework

### Current Automated Test & Eval Suite (**96/96 pytest + 16/16 Offline Evals + Calibrated Live Golden Evals · 0 ESLint Warnings · Clean Vite Build · Headless Chrome Verified**)

| Suite | File | Scope & Verified Coverage |
| :--- | :--- | :--- |
| **Moodboard, Media, Geocode, Spatial Agent & Auth** | `backend/tests/test_moodboard_api.py` (17 tests) | Multi-provider photo relevance & portrait/diagram filtering, Nominatim compound-landmark geocoding & viewbox anchoring, haversine distance-based day clustering in `/api/planner/itinerary/agent`, `/api/planner/ask`, `"cache"`/non-destination `general_answer` guardrail, enriched Explore & journal `board_items`/`dates` sync, and auth client reuse + transient retry (`503` vs `401`) |
| **Tier 1 Offline Agent Eval Harness** | `backend/evals/run_evals.py` + `test_evals_suite.py` (16 cases, 9 tests) | `source_grounding_rate: 100.0%`, `constraint_satisfaction_rate: 100.0%`, `validation_catch_rate: 100.0%`, `injection_defense_rate: 100.0%`, `booking_safety_rate: 100.0%`, `p95_latency_ms: ~55 ms` (including Duffel drift loop, 410 Gone offer fallback, injection blocking, and sandbox order flow) |
| **Tier 2 Live Golden Evals & Calibrated LLM-as-a-Judge** | `live_golden.jsonl` (16 cases) + `judge_calibration.jsonl` (30 cases) | Live `--live` runner against Gemini/Tavily/Duffel/Trivago MCP/Unsplash/Nominatim: **100%** on `explore_moodboard`, `explore_guardrail` (`"cache"`, `"what is kubernetes"`, gibberish), `board_distance` (`worst_intraday_km: 13.85 km`), and `ask_panel` (**4.67/5.0** judge avg; **4.85/5.0** on live trip plans); measures SSE TTFT (**3.19 ms avg / 3.47 ms P95**), token + USD/INR cost (**$0.0045–$0.0047 / ₹0.38–₹0.40 per full trip**), saves exact `judge_input` payloads, and calibrates `LLMJudgeRubric` against 30 human-scored examples (**96.5% binary agreement**, **93.1% within 1 pt**, **MAE 0.538**, **Pearson r 0.8314**) |
| **4-Layer Guardrail Tests** | `backend/tests/test_guardrails.py` (7 tests) | Pre-LLM PII redaction, zero-LLM injection blocking, scope filtering, tool allowlist/budget caps, SSRF/web-injection quarantine, output trust downgrade + URL grounding + math check, tampered option rejection & idempotency |
| **Caching, Prompt & Routing** | `backend/tests/test_caching_and_routing.py` (7 tests) | Versioned prompt registry, static-first prefix caching, SQLite persistence & Tavily credit savings, `ModelRouter` tier escalation & cache-hit telemetry, Upstash Redis REST `SET/GET/DEL/SCAN`, outage fail-open + circuit breaker, `/health` cache reporting |
| **Domain, Currency & FX** | `backend/tests/test_planner_domains.py` (10 tests) | Currency priority (`prompt > origin/IATA > browser locale > destination > USD`), word-boundary currency detection, FX timeout & indicative fallback, live LLM Chat intake merging, Supabase journal & saved-place auth/CRUD, SSRF/XSS URL & 256KB payload guards |
| **Explore & Ambient Weather** | `backend/tests/test_explore_api.py` (8 tests) | Auth enforcement (`401`), live LLM spread generation, curated/OSM fallback, injection blocking, PII redaction, Open-Meteo ambient weather formatting |
| **Duffel & Checkpointing** | `backend/tests/test_duffel_and_checkpoint.py` (4 tests) | Duffel fare-drift re-evaluation loop, SQLite checkpoint `interrupt()`/`Command(resume=...)`, expired offer fallback, FX/OSM/quarantine extractor, SSE stream & feedback endpoints |
| **LangGraph, Orchestrator, API & Persistence** | `test_agent_graph.py` (4) · `test_orchestrator.py` (6) · `test_api.py` (3) · `test_saved_itineraries_api.py` (12) · `test_prompts.py` (3) · `test_weather.py` (1) | Full graph execution, Gemini → Groq failover, Groq `json_schema` resolution, append-only versioned persistence, non-destructive restore |

---

## 3. Resume Bullet Point Bank (Pick & Tailor by JD)

> **How to use:** Pick 3–5 bullets per role from the categories below depending on the target Job Description (JD). Every claim below is backed directly by code and tests in this repository.

### A. Agentic AI / LLM Engineer JDs

1. **Architected a 10-node LangGraph `StateGraph` agentic travel workflow** (`input_guard → planning → research → quarantine_extract → evaluation → validation → review → output_guard → booking_gate → booking_assist`) with SQLite checkpointing, real `interrupt()`/`Command(resume=...)` HITL pauses, a bounded price-drift re-evaluation loop, and SSE streaming.
2. **Engineered tiered LLM routing and static-first prompt caching** (`ModelRouter` across `fast`, `standard`, and `pro` tiers with `Gemini` primary → `Groq` automatic failover, versioned prompt registry, and immutable schema-first prefixes), optimizing latency, token cost, and provider resilience.
3. **Built concurrent multi-source travel research** using `asyncio.gather` across Duffel Flight Offers, OpenStreetMap Overpass stays/POIs, Open-Meteo weather, Tavily web search, and live Frankfurter FX rates—isolating read-only research tools from booking actions via per-node `TOOL_ALLOWLIST` policies.
4. **Separated LLM reasoning from deterministic financial and validation logic**, restricting LLMs to intake, itinerary generation, and chat edits while executing candidate ranking, local-currency FX conversion, budget variance checks, and Duffel offer-drift validation in pure Python.
5. **Designed an interactive Human-in-the-Loop (HITL) approval checkpoint** (`POST /api/trips/select-options`, `POST /api/trips/approve-booking`) that enforces explicit user sign-off before executing Duffel sandbox orders or unlocking provider handoffs, auto-revoking approval whenever selections change.
6. **Implemented conversational LLM intake and stateful itinerary editing** (`POST /api/trips/intake`, `/edit`, `/plan/stream`) that extracts structured trip specs, batches missing-field clarification chips, and preserves selected bookings and cost ledgers across multi-turn edits.
7. **Built a spatial Itinerary Board Agent (`POST /api/planner/itinerary/agent`) and contextual Ask endpoint (`POST /api/planner/ask`)** that geocode saved stops via Nominatim, cluster nearby POIs into daily routes using haversine distance and nearest-neighbor ordering, and reshape itineraries via structured LLM output with deterministic fallback.

---

### B. AI Safety, Guardrails & Evals Engineer JDs

8. **Engineered a 4-layer defense-in-depth guardrail framework (`guardrails.py`, ~980 LOC)** spanning Input, Tool, Output, and Action layers—defending against prompt injection, PII leakage, SSRF, tool-budget exhaustion, ungrounded URLs, and unauthorized bookings.
9. **Built an untrusted web quarantine pipeline (`sanitize_untrusted_web_content` + `quarantine_extract`)** that blocks non-HTTPS/private-IP SSRF URLs, strips scripts/HTML/zero-width Unicode characters, neutralizes indirect prompt injections, and extracts structured facts via a `fast`-tier schema before entering main agent state.
10. **Implemented pre-LLM PII redaction and zero-LLM injection blocking**, masking emails, phone numbers, Luhn-validated cards, SSNs, and passports before external API calls and rejecting adversarial prompts with HTTP `400`.
11. **Enforced output truthfulness via an automated `output_guard` node**, applying a 3-tier trust taxonomy (`VERIFIED` / `ESTIMATED` / `HANDOFF`), downgrading unverified price claims lacking structured API timestamps, blocking ungrounded URLs, and verifying deterministic cost math.
12. **Built a 2-tier offline + live golden agent eval harness (`run_evals.py`, `graders.py`) and 96-test pytest suite**, achieving **100.0%** across Tier 1 deterministic gates (`source_grounding`, `constraint_satisfaction`, `validation_catch`, `injection_defense`, `booking_safety`) and adding Tier 2 `--live` evals measuring haversine intra-day distance (`worst_intraday_km: 13.85 km`), SSE TTFT (`3.19 ms` avg), token + USD/INR cost (`$0.0045–$0.0047` / `₹0.38–₹0.40` per trip), and a **30-example human-calibrated LLM-as-a-Judge** (**96.5% binary agreement**, **Pearson r 0.83**).
13. **Added per-trip `ToolCallBudget` caps and `BookingIdempotencyGuard`**, limiting Tavily (`<= 6`) and total tool calls (`<= 12`) per run while rejecting tampered option IDs, expired offers (`409`), and duplicate approval submissions.

---

### C. Backend / Platform / Distributed Systems JDs

14. **Architected a domain-driven 31-endpoint FastAPI backend** across 5 modules (`explore`, `chat`, `booking`, `journals`, `itineraries`) with strict Pydantic v2 envelopes (`extra="forbid"`), dependency-injected boundaries, and structured JSON logging.
15. **Built a multi-backend `TTLCache` supporting Upstash Redis REST, SQLite, and in-memory storage** with zero extra Python dependencies (`httpx`), prefix-scoped `SCAN`+`DEL` clearing, a bounded local mirror, 30s circuit-breaker fail-open on Redis outages, and live `/health` cache telemetry.
16. **Engineered multi-cloud backend failover and resilient Supabase auth (`apiFetch`, `auth.py`)**, routing live traffic to **Railway** primary with automatic **Render** failover, deduplicated single-flight client JWT refresh + `401` retry, and server-side client reuse with a 45s token cache and `503` vs `401` separation.
17. **Built a multi-provider travel media & geocoding pipeline (`photo_service.py`, `geocode_service.py`)** combining Wikipedia, Wikimedia Commons, Unsplash, Pexels, and Openverse with destination-scoped relevance/diagram filtering and politeness-locked bounded Nominatim geocoding with disk + memory caching.
18. **Implemented append-only trip versioning and multi-tenant isolation in PostgreSQL (Supabase)** using Row-Level Security (RLS) scoped to `auth.uid()`, partial-unique-index idempotent saves, and non-destructive version restores across itineraries, journals (`board_items`/`dates`), saved places, and HITL feedback.

---

### D. Full-Stack & Frontend / Product Engineer JDs

19. **Designed and built a pure-white scrapbook 4-tab travel workspace (*Ghumo*) in React 18 + Vite** featuring **Explore** (horizontal wheel/arrow-key moodboard with Hero spreads, tilted polaroids, MapLibre GL + Carto Positron route maps, conditional calendar picker, and `GeneralAnswerPopup`), **Chat**, **Itinerary**, and a separate **Bookings** view (`AgenticBookingHub`).
20. **Built a custom 2D Pan/Zoom Itinerary Moodboard Canvas (`boardCamera.js`, `boardArrange.js`, `AskPanel.jsx`)** with 60Hz/120Hz delta-time normalized rAF camera easing, pointer-anchored pinch/Cmd-wheel zoom, deterministic 2-column masonry across `Planned hotels` / `Day 1..N` / `Favourites`, cross-day drag-and-drop, and a smart intent-routing prompt dock.
21. **Implemented 3-way real-time state sync (`Explore ↔ Chat ↔ Itinerary`) and a currency-based Budget Range Slider**, unifying hearted places, flying-heart `SavedIsland` animations, Chat-to-Explore auto-carryover, automatic local-currency detection (`INR` `₹10,000–₹5,00,000` by `₹2,000`, `USD`, `EUR`, `GBP`, `JPY`, etc.), and instant FX toggling across Chat and Bookings.
22. **Engineered resilient SPA UX patterns** including Supabase OAuth/magic-link inline auth modals, deduplicated token refresh on tab wakeup, `React.lazy` route splitting, `sessionStorage`/`localStorage` workspace recovery, and cloud journal syncing—verified with 0 ESLint warnings and headless Chrome smoke checks.

---

### E. Compact High-Impact Bullets (For Tight 1-Page Resumes — Pick 3–4)

- **LangGraph Agentic Pipeline:** Built a 10-node LangGraph travel-planning agent (FastAPI, 31 REST/SSE endpoints, tiered Gemini/Groq routing, static-first prompt caching, SQLite `interrupt()`/`Command(resume=...)` HITL) conducting parallel Duffel/OSM/Nominatim/Open-Meteo/Tavily/FX research and haversine distance-based day clustering.
- **AI Guardrails & 2-Tier Eval Harness:** Engineered 4-layer Input/Tool/Output/Action guardrails (pre-LLM Luhn PII redaction, SSRF & web-injection quarantine, non-destination Explore guardrails, trust-level downgrading, tool budgets, idempotent approvals), verified by **96 pytest tests**, a **16-case offline eval gate (100% pass rate)**, and a **live golden eval + 30-example human-calibrated LLM-as-a-Judge** (**96.5% agreement**, **r = 0.83**, SSE TTFT & per-trip USD/INR cost tracking).
- **Distributed Caching, Auth Resilience & Multi-Cloud Failover:** Implemented an Upstash Redis REST `TTLCache` with 30s circuit-breaker fail-open, Supabase Postgres RLS with append-only trip versioning, deduplicated JWT refresh + 401 retry / 503 separation, and Railway-primary → Render-fallback client routing.
- **Scrapbook Moodboard & 2D Pan/Zoom React Workspace:** Built the *Ghumo* React 18 + Vite 4-tab planner (`Explore ↔ Chat ↔ Itinerary ↔ Bookings`) with a 60/120Hz 2D pan/zoom moodboard canvas, MapLibre GL + Carto Positron route maps, 3-way live state sync, currency-based budget range slider, and explicit Duffel booking approval gates.

---

## 4. Quick JD Mapping Cheat Sheet

| If the JD emphasizes... | Pick Bullets From... |
| :--- | :--- |
| **Agentic AI / LangGraph / LLM Orchestration** | `#1, #2, #3, #4, #5, #6, #7` |
| **AI Safety / Guardrails / Red-Teaming / Evals** | `#8, #9, #10, #11, #12, #13` |
| **Backend / Distributed Systems / Platform** | `#14, #15, #16, #17, #18` + `#2` |
| **Full-Stack AI Product Engineer** | `#1, #5, #7, #16, #19, #20, #21` |
| **Frontend / React / Product UX** | `#16, #19, #20, #21, #22` + `#5` |
