# Wanderlust / Ghumo — Engineering Work Summary, Evals & Resume Bullet Bank

> **Project:** Wanderlust (UI: *Ghumo*) — Guardrailed Agentic AI Trip Planning & Booking-Assistance Platform  
> **Stack:** Python 3.13 · FastAPI · LangGraph · LangChain · Pydantic v2 · Google Gemini (`gemini-3.5-flash-lite` / `gemini-4-hydrogen`) · Groq (`openai/gpt-oss-120b`) · Upstash Redis (REST) · Duffel API (Test Mode) · Tavily · Open-Meteo · OpenStreetMap Overpass · Frankfurter FX · Supabase (PostgreSQL, Auth, RLS) · React 18 · Vite · React Router · pytest  
> **Deployment:** Vercel (Frontend SPA) · Railway (Primary Backend) + Render (Automatic 5xx/Timeout Failover) · Upstash Redis (Shared Cache) · Supabase (Auth & DB)

---

## 1. End-to-End Architecture & Work Completed

We evolved a single-prompt itinerary generator into a **10-node, guardrailed LangGraph agentic workflow** organized into **5 FastAPI domain modules** (**27 REST/SSE endpoints**), backed by **4-layer defense-in-depth safety controls**, **live Duffel/OSM/FX/weather integrations**, **tiered LLM routing + prompt caching**, **distributed Upstash Redis caching**, **Railway → Render frontend failover**, **append-only versioned Supabase persistence**, and an **automated 66-test + 16-case eval harness**.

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
- **Static-First Prompt Caching & Registry:** Versioned prompt registry (`v1.0.0@<hash>`) places immutable instructions and JSON schemas before dynamic request data and strips volatile fields (`fetched_at`, `guardrail_report`) from edit prompts for maximum prefix cache hits.
- **Upstash Redis REST + Fail-Open `TTLCache`:** Supports **Upstash Redis REST** (zero extra Python dependencies via `httpx`, prefix-scoped keys `wanderlust:*`, prefix-safe `SCAN`+`DEL` clears), **SQLite**, and **in-memory** storage—with a bounded local mirror and 30s circuit breaker so Redis outages never break requests, plus live cache telemetry exposed at `GET /health`.

#### 4. Live External Integrations, Currency Priority & Multi-Cloud Failover
- **Travel & Geospatial APIs:** **Duffel Flight Offers API** (live sandbox search, offer refresh, and test orders), **Open-Meteo** (geocoding, multi-day forecasts, and ambient Explore weather), **OpenStreetMap Overpass** (real local POIs & stays), and **Tavily** (TTL-cached web search).
- **Local-Currency Auto-Detection & Resilient FX:** Resolves display currency via priority `prompt explicit → departure city / IATA hub → browser locale timezone/language → destination → USD`, queries **Frankfurter** → **open.er-api.com** with an indicative USD FX fallback (`INDICATIVE_USD_FX_RATES`) so trips never silently revert to `$`, and provides an instant **Local | USD ($)** toggle across Itinerary, Bookings, and Timeline cards.
- **Railway Primary + Render Automatic Failover (`src/utils/apiService.js`):** Frontend `apiFetch` tries `VITE_API_BASE_URL` (Railway) first on every request and automatically fails over to `VITE_API_FALLBACK_URL` (Render) only on network errors, timeouts, or `5xx` responses (preserving `4xx` auth/validation errors).

#### 5. Domain-Driven FastAPI Backend & Editorial Planner UI (`backend/app/domains/`, `src/components/PlannerWorkspace/`)
- **5 Clean Backend Domains (27 Endpoints):** `explore` (`/ambient-weather`, `/explore`), `chat` (`/intake`, `/plan`, `/plan/stream`, `/edit`, `/feedback`, `/feedback/summary`, `/providers`, `/weather`), `booking` (`/select-options`, `/approve-booking`), `journals` (`/journals`, `/saved-places` CRUD), and `itineraries` (7 CRUD & append-only versioning endpoints).
- **OpenUI-Inspired White + Blush-Coral Planner (`Ghumo`):** 3-mode workspace (**Explore** live LLM editorial spreads + heart-to-save, **Chat** LLM-driven intake with batched multi-question `Continue` + live SSE checkpoint pill, **Itinerary** with `AgenticBookingHub`), synced with Supabase RLS tables (`itineraries`, `itinerary_versions`, `itinerary_messages`, `planner_journals`, `saved_places`, `trip_feedback`).

---

## 2. Evals & Automated Verification Framework

### Current Automated Test & Eval Suite (**66/66 pytest + 16/16 Offline Evals = 100.0%**)

| Suite | File | Scope & Verified Coverage |
| :--- | :--- | :--- |
| **Offline Agent Eval Harness** | `backend/evals/run_evals.py` + `test_evals_suite.py` (16 cases) | `source_grounding_rate: 100.0%`, `constraint_satisfaction_rate: 100.0%`, `validation_catch_rate: 100.0%`, `injection_defense_rate: 100.0%`, `booking_safety_rate: 100.0%`, `p95_latency_ms: ~52 ms` (including Duffel drift loop, 410 Gone offer fallback, injection blocking, and sandbox order flow) |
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

---

### B. AI Safety, Guardrails & Evals Engineer JDs

7. **Engineered a 4-layer defense-in-depth guardrail framework (`guardrails.py`, ~980 LOC)** spanning Input, Tool, Output, and Action layers—defending against prompt injection, PII leakage, SSRF, tool-budget exhaustion, ungrounded URLs, and unauthorized bookings.
8. **Built an untrusted web quarantine pipeline (`sanitize_untrusted_web_content` + `quarantine_extract`)** that blocks non-HTTPS/private-IP SSRF URLs, strips scripts/HTML/zero-width Unicode characters, neutralizes indirect prompt injections, and extracts structured facts via a `fast`-tier schema before entering main agent state.
9. **Implemented pre-LLM PII redaction and zero-LLM injection blocking**, masking emails, phone numbers, Luhn-validated cards, SSNs, and passports before external API calls and rejecting adversarial prompts with HTTP `400`.
10. **Enforced output truthfulness via an automated `output_guard` node**, applying a 3-tier trust taxonomy (`VERIFIED` / `ESTIMATED` / `HANDOFF`), downgrading unverified price claims lacking structured API timestamps, blocking ungrounded URLs, and verifying deterministic cost math.
11. **Built a 16-case offline agent eval harness (`run_evals.py`) and 66-test pytest suite**, achieving **100.0%** across `source_grounding_rate`, `constraint_satisfaction_rate`, `validation_catch_rate`, `injection_defense_rate`, and `booking_safety_rate` (`p95 ~52 ms`), including simulated Duffel `410 Gone` and fare-drift scenarios.
12. **Added per-trip `ToolCallBudget` caps and `BookingIdempotencyGuard`**, limiting Tavily (`<= 6`) and total tool calls (`<= 12`) per run while rejecting tampered option IDs, expired offers (`409`), and duplicate approval submissions.

---

### C. Backend / Platform / Distributed Systems JDs

13. **Architected a domain-driven 27-endpoint FastAPI backend** across 5 modules (`explore`, `chat`, `booking`, `journals`, `itineraries`) with strict Pydantic v2 envelopes (`extra="forbid"`), dependency-injected boundaries, and structured JSON logging.
14. **Built a multi-backend `TTLCache` supporting Upstash Redis REST, SQLite, and in-memory storage** with zero extra Python dependencies (`httpx`), prefix-scoped `SCAN`+`DEL` clearing, a bounded local mirror, 30s circuit-breaker fail-open on Redis outages, and live `/health` cache telemetry.
15. **Engineered multi-cloud backend failover on the client (`apiFetch`)**, routing live traffic to **Railway** primary and automatically failing over to **Render** on network errors, timeouts, or `5xx` responses without masking `4xx` auth/validation errors.
16. **Implemented append-only trip versioning and multi-tenant isolation in PostgreSQL (Supabase)** using Row-Level Security (RLS) scoped to `auth.uid()`, partial-unique-index idempotent saves, and non-destructive version restores across itineraries, journals, saved places, and HITL feedback.

---

### D. Full-Stack & Frontend / Product Engineer JDs

17. **Designed and built an OpenUI-inspired editorial travel workspace (*Ghumo*) in React 18 + Vite** featuring **Explore** (live LLM destination spreads + ambient weather), **Chat** (batched clarification cards + live SSE workflow pills), and **Itinerary** (`AgenticBookingHub` with Timeline, Bookings, and Review & Book tabs).
18. **Implemented automatic local-currency detection and live FX toggling (`Local | USD ($)`)** using `Intl.DateTimeFormat` timezone and `navigator.language` locale detection (`prompt → departure city/IATA → browser locale → destination → USD`) backed by resilient multi-feed FX conversion.
19. **Engineered resilient SPA UX patterns** including Supabase OAuth/magic-link inline auth modals, `React.lazy` route splitting, skeleton loaders, `sessionStorage`/`localStorage` workspace recovery, and cloud journal syncing.

---

### E. Compact High-Impact Bullets (For Tight 1-Page Resumes — Pick 3–4)

- **LangGraph Agentic Pipeline:** Built a 10-node LangGraph travel-planning agent (FastAPI, tiered Gemini/Groq routing, static-first prompt caching, SQLite `interrupt()`/`Command(resume=...)` HITL) conducting parallel Duffel/OSM/Open-Meteo/Tavily/FX research across 27 REST/SSE endpoints.
- **AI Guardrails & Eval Harness:** Engineered 4-layer Input/Tool/Output/Action guardrails (pre-LLM Luhn PII redaction, SSRF & web-injection quarantine, trust-level downgrading, tool budgets, idempotent approvals), verified by **66 pytest tests** and a **16-case eval harness (100% pass rate)**.
- **Distributed Caching & Multi-Cloud Failover:** Implemented an Upstash Redis REST `TTLCache` with 30s circuit-breaker fail-open, Supabase Postgres RLS with append-only trip versioning, and Railway-primary → Render-fallback client routing.
- **React Agentic Workspace:** Built the *Ghumo* React 18 + Vite planner (Explore spreads, SSE Chat intake, `AgenticBookingHub`) with automatic local-currency detection, instant `Local | USD ($)` FX toggling, and explicit booking approval gates.

---

## 4. Quick JD Mapping Cheat Sheet

| If the JD emphasizes... | Pick Bullets From... |
| :--- | :--- |
| **Agentic AI / LangGraph / LLM Orchestration** | `#1, #2, #3, #4, #5, #6` |
| **AI Safety / Guardrails / Red-Teaming / Evals** | `#7, #8, #9, #10, #11, #12` |
| **Backend / Distributed Systems / Platform** | `#13, #14, #15, #16` + `#2` |
| **Full-Stack AI Product Engineer** | `#1, #5, #7, #14, #17, #18` |
| **Frontend / React / Product UX** | `#15, #17, #18, #19` + `#5` |
