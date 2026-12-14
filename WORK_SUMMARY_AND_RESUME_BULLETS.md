# Wanderlust / Ghumo — Engineering Work Summary (Gates 1–8), Evals & Resume Bullet Bank

> **Project:** Wanderlust (rebranded UI: *Ghumo*) — Guardrailed Agentic AI Trip Planning & Booking-Assistance Platform  
> **Stack:** Python 3.13 · FastAPI · LangGraph · LangChain · Pydantic v2 · Google Gemini 2.5 Flash · Groq · Tavily · Open-Meteo · Supabase (PostgreSQL, Auth, RLS) · React 18 · Vite · React Router · pytest  
> **Deployment:** Vercel (Frontend) · Render (`render.yaml`, Backend) · Supabase (Auth & DB) — 100% Free-Tier Deployable

---

## 1. End-to-End Architecture & Work Completed (Through Gate 8)

We evolved a single-prompt itinerary generator into a **multi-stage, guardrailed LangGraph agentic workflow** with **14 REST API endpoints**, **4-layer defense-in-depth safety controls**, **honest trust labeling**, **human-in-the-loop (HITL) booking approval**, **append-only versioned persistence**, and a **36-test automated verification suite**.

### System Pipeline (Gates 1–8)

```mermaid
flowchart TD
    U([User / React UI]) --> G1[Gate 1: Input Guard\nPII Redaction · Injection Screen · Scope Check]
    G1 -- Blocked 400 --> ERR([Structured Error Envelope])
    G1 -- Clean + Budget Init --> G2[Gate 2: Intake & Planning LLM\nClarifying Qs · Gemini -> Groq Failover · Strict JSON]
    G2 -- All Providers Failed 502 --> ERR
    G2 --> G3[Gate 3: Parallel Multi-Source Research\nFlights · Stays · Transit · Open-Meteo · Tavily]
    G3 --> G4[Gate 4: Untrusted Web Quarantine\nHTML/Script Strip · SSRF Block · Injection Neutralizer]
    G4 --> G5[Gate 5: Deterministic Evaluation\nFit Scoring · Ranking · Exact Cost Breakdown]
    G5 --> G6[Gate 6: Validation & Policy Check\nBudget · Weather · Schedule · Exclusions Report]
    G6 --> G7[Gate 7: Output Guard\nHonesty Downgrade · URL Grounding · PII & Math Check]
    G7 --> G8{Gate 8: HITL Review & Approval Gate\nOption Verification · Idempotency · Guided Handoff}
    G8 -- Swap Options --> G5
    G8 -- Explicit Approval --> HANDOFF([Unlocked Verified Provider Links\nZero Unauthorized Charges])
```

---

### Gate-by-Gate Breakdown of Implemented Work

#### Gate 1 — Input Guard (`backend/app/services/guardrails.py`, `agent_graph.py`, `trips.py`)
- **Pre-LLM PII Redaction (`redact_pii`):** Automatically scrubs emails (`[REDACTED_EMAIL]`), international/local phone numbers (`[REDACTED_PHONE]`), Luhn-validated & 16-digit payment cards (`[REDACTED_CARD]`), SSNs, and passport numbers (`[REDACTED_ID]`) before any user input touches Gemini or Groq (protecting privacy on free-tier LLM endpoints).
- **Prompt Injection & Jailbreak Screening (`detect_prompt_injection`):** Blocks instruction overrides, system-prompt exfiltration attempts, approval-gate bypass attempts, role/delimiter spoofing (`<system>`, `[INST]`), and unauthorized action directives across `/intake`, `/plan`, `/edit`, `/select-options`, and `/approve-booking` with HTTP `400` before invoking any LLM.
- **Travel-Only Scope Guard (`check_travel_scope`):** Rejects off-topic abuse (code/malware generation, cyber abuse, medical/finance advice) while permitting short natural-language travel edits (e.g., *"Make day 1 more indoor"*).
- **Invisible Character Stripping:** Strips zero-width Unicode smuggling characters (`\u200b`–`\u200f`, `\u202a`–`\u202e`, `\ufeff`).

#### Gate 2 — Natural-Language Intake & Resilient Planning (`travel_tools.py`, `agent_graph.py`, `providers/`)
- **Conversational Intake (`POST /api/trips/intake`):** Extracts origin, destination, duration (1–10 days), start date, traveler count (1–20), budget tier/amount, and style preferences from freeform text; asks targeted `ClarificationQuestion` prompts when essentials are missing.
- **Multi-Provider LLM Failover (`providers/factory.py`, `gemini.py`, `groq.py`):** Config-driven provider chain (`Gemini 2.5 Flash` primary → `Groq` fallback) behind a unified `AIProvider` interface with structured JSON output (`json_schema` / `json_mode`) and timeout handling (`35s`).
- **Strict Output Normalization (`schemas/trips.py`):** Strict Pydantic v2 models (`extra="forbid"`) + `normalize_provider_trip_plan` coerce messy LLM responses into guaranteed `DayPlan` / `Activity` structures.
- **Hardened System Prompts (`prompts.py`):** Explicitly enforces untrusted-data boundaries, anti-fabrication rules, and zero premature booking claims.

#### Gate 3 — Parallel Multi-Source Research & Tool Budgets (`agent_graph.py`, `travel_tools.py`, `weather.py`)
- **Concurrent Research Fan-Out:** Executes flight discovery, stay discovery, and local transport research concurrently via `asyncio.gather`, paired with **Open-Meteo** geocoding and multi-day forecast enrichment (gracefully degrading on weather errors).
- **Per-Node Tool Allowlist (`TOOL_ALLOWLIST`):** Enforces least-privilege tool isolation—the `research` node is strictly read-only and is blocked (`403`) from invoking any booking tool.
- **Cost-Capping Tool Budgets (`ToolCallBudget`):** Enforces configurable per-trip caps (`MAX_TAVILY_CALLS_PER_TRIP=6`, `MAX_TOOL_CALLS_PER_TRIP=12`) to protect monthly free-tier Tavily quotas (1,000 credits/mo) and prevent runaway loops, degrading gracefully to estimates/handoffs when exhausted.

#### Gate 4 — Untrusted Web Content Quarantine (`guardrails.py`, `travel_tools.py`)
- **Retrieval Sanitization (`sanitize_untrusted_web_content` → `QuarantinedSource`):** Treats all Tavily/web results strictly as untrusted data.
- **SSRF & Scheme Protection (`is_safe_public_https_url`):** Drops non-HTTPS, `javascript:`, `localhost`, loopback, and RFC-1918 private-IP URLs.
- **HTML & Injection Neutralization:** Strips `<script>`, `<style>`, `<iframe>`, HTML comments/tags, and zero-width characters; detects and quarantines web pages containing embedded prompt injections before snippets enter agent state; tracks verified fetched URLs in `budget.fetched_urls`.

#### Gate 5 — Deterministic Evaluation & Cost Modeling (`travel_tools.py`, `agent_graph.py`)
- **Deterministic Candidate Ranking (`evaluate_and_rank_options`):** Scores and ranks flights, stays, and local transit by fit score, budget tier alignment, travel time, baggage, and cancellation flexibility—zero LLM arithmetic.
- **Exact Cost Ledger (`compute_cost_breakdown`):** Calculates total and per-person trip costs (`flights + stays + transport + activities`), checks budget-target compliance (`within_budget`), and lists explicit exclusions (city tourist taxes, visas, travel insurance, excess baggage).

#### Gate 6 — Price, Policy & Schedule Validation (`travel_tools.py`, `agent_graph.py`)
- **Timestamped `ValidationReport`:** Evaluates selected flights, stays, transit, and trip window against dates/weather and budget targets; surfaces structured `ValidationItem` records, cancellation summaries, exclusions, and warning flags (missing origin, flexible dates, over-budget selections, unverified market estimates).

#### Gate 7 — Output Guard & Truthfulness Enforcement (`guardrails.py`, `agent_graph.py`)
- **Honest Trust Taxonomy (`VERIFIED` / `ESTIMATED` / `HANDOFF`):** Eliminated synthetic over-claiming—estimated market fares and web-context items are explicitly labeled `ESTIMATED` or `HANDOFF` with `fetched_at` timestamps; `run_output_guard` automatically downgrades any option falsely claiming `verified=True` without live structured API evidence.
- **URL Grounding Enforcement (`_is_grounded_url`):** Verifies every option URL, booking link, and inline URL in itinerary descriptions/summaries against fetched source URLs and `TRUSTED_BOOKING_DOMAINS`, replacing or stripping ungrounded/malicious links.
- **False-Booking & PII Output Scrubbing:** Strips any hallucinated *"officially booked / payment charged"* text or leaked PII from LLM outputs and deterministically corrects any cost-total drift.
- **Auditability (`GuardrailReport`):** Every response carries structured telemetry (`pii_redacted`, `injection_checks_passed`, `tool_calls_used`, `tavily_calls_used`, `downgraded_claims`, `blocked_urls`, `events[]`).

#### Gate 8 — Human-in-the-Loop (HITL) Review & Approval Gate (`agent_graph.py`, `guardrails.py`, `AgenticBookingHub`)
- **Interactive Option Reselection (`POST /api/trips/select-options`):** Swapping any flight, stay, or transit option re-runs evaluation, cost math, validation, and output guardrails, and automatically revokes prior approval until the user reviews the updated terms.
- **Explicit Approval Checkpoint (`POST /api/trips/approve-booking`):** Booking handoff links remain locked (`awaiting_approval`) until explicit approval (`approved=True`) is submitted. System never marks a booking `"confirmed"` without a provider order response (`provider_integration_status="guided_redirect_only"`).
- **Tampered Option Rejection (`guard_booking_approval_request`):** Rejects approvals referencing ghost/non-existent flight, stay, or transport IDs (`400`).
- **Idempotency Protection (`BookingIdempotencyGuard`):** Tracks `idempotency_key` (client-supplied or SHA-256 deterministic hash) so double-clicks or network retries reuse the original approval record (`idempotent_approval_reused`) instead of re-executing.

---

### Supporting Platform, Persistence & Frontend Work

- **Supabase Auth & Append-Only Versioned Persistence (`itinerary_store.py`, `itineraries.py`, `supabase/schema.sql`):**
  - 7 authenticated CRUD & versioning endpoints (`POST/GET/DELETE /api/itineraries`, persistent `/edit`, `/versions/:n` preview, `/versions/:n/restore`).
  - Append-only `itinerary_versions` table—restoring an older version writes a new latest version so history is never overwritten.
  - Database-level idempotent saves via partial unique index on `(user_id, client_request_id)`.
  - PostgreSQL **Row-Level Security (RLS)** scoping `user_profiles`, `itineraries`, `itinerary_versions`, and `itinerary_messages` to `auth.uid()`, paired with backend JWT verification (`auth.py`).
- **Frontend & Design System (`DESIGN.md`, `PRODUCT.md`, `src/components/`):**
  - Rebranded UI to **Ghumo** with a documented editorial design system (*"Overland Timetable Folio"* — Fraunces serif, Plus Jakarta Sans, JetBrains Mono tabular pricing, warm sandstone palette).
  - Built **AgenticBookingHub** (`848` LOC JSX + `967` LOC CSS): 3-tab workspace (*Timeline*, *Bookings*, *Review & Book*), clickable 6-step workflow checkpoint rail, inline budget/validation ledger, trust badges, and explicit approval gate.
  - Added `FlightArc`, `ChatPanel`, `WeatherPreview`, `SavedTripsScreen`, OAuth redirect draft auto-save recovery, `React.lazy` route-level code splitting, `RouteErrorBoundary`, and skeleton loaders for cold-start resilience.

---

## 2. Evals & Automated Verification Framework

### Current Automated Test & Behavioral Eval Suite (**36/36 Passing in 0.85s**)

| Test Suite | File | Scope & Eval Coverage |
| :--- | :--- | :--- |
| **4-Layer Guardrail & Adversarial Evals** | `backend/tests/test_guardrails.py` (7 tests) | Pre-LLM PII redaction (email, phone, Luhn card, passport), API prompt-injection blocking with zero LLM calls, off-topic scope filtering vs. valid travel edits, tool allowlist & Tavily budget caps, web SSRF & indirect prompt-injection quarantine, output trust downgrade + bad URL blocking + cost math correction, tampered option-ID rejection & booking approval idempotency |
| **LangGraph Workflow Evals** | `backend/tests/test_agent_graph.py` (4 tests) | Missing-field clarification intake, complete NL spec extraction, full graph execution (itinerary + candidates + cost + validation + 6 checkpoints + approval gate), `/select-options` re-evaluation & `/approve-booking` state transitions |
| **Orchestrator & Failover Evals** | `backend/tests/test_orchestrator.py` (6 tests) | Gemini → Groq automatic failover, weather context injection, stateful chat edit context, all-provider failure envelopes (`502`), loose LLM JSON coercion, Groq `json_schema` vs `json_mode` resolution |
| **API Contract Tests** | `backend/tests/test_api.py` (3 tests) | Envelope contracts for `/api/trips/plan`, `/api/trips/edit`, `/api/trips/weather` |
| **Persistence, Auth & Versioning Tests** | `backend/tests/test_saved_itineraries_api.py` (12 tests) | Auth enforcement (`401`), idempotent saves, list/detail/404 envelopes, persistent chat edits creating new versions, version preview, non-destructive restore, delete |
| **Prompt & Weather Tests** | `test_prompts.py` (3) · `test_weather.py` (1) | Normalized prompt construction, weather context formatting, Open-Meteo geocoding/forecast normalization |

### Production 3-Tier Eval Matrix (Designed & Tracked KPIs)

| Eval Tier | Mechanism | Target KPI / Gate |
| :--- | :--- | :--- |
| **Tier 1 — Deterministic & Safety Evals** *(Implemented in pytest)* | Schema validity (`extra="forbid"`), exact budget math, zero synthetic `VERIFIED` claims, zero ungrounded/SSRF URLs, PII redaction before LLM, injection blocking, idempotency | **100%** pass gate on every commit (`injection_defense_rate = 100%`, `booking_safety_rate = 100%`, `source_grounding_rate = 100%`) |
| **Tier 2 — Trajectory, Budget & Resilience Evals** *(Partially implemented; extensible to mock drift datasets)* | Missing-field clarification trigger, Gemini → Groq failover, Tavily credit cap enforcement (`<= 6` calls/trip), validation loop-back on price drift/expired offer | **100%** bounded execution (zero infinite loops, `<= max_tool_calls`) |
| **Tier 3 — Quality & Online HITL Evals** *(Designed roadmap)* | LLM-as-a-Judge rubric (`gemini-2.5-flash`) for pacing/preference fit + implicit HITL signals (option override rate, chat edit intents, approval conversion) mined into regression datasets | Tracked across prompt versions (`constraint_satisfaction_rate`, `p95_latency_ms`, `override_rate`) |

---

## 3. Resume Bullet Point Bank (Pick & Tailor by JD)

> **How to use:** Pick 3–5 bullets per role from the categories below depending on the target Job Description (JD). Every claim below is backed directly by code and tests in this repository.

---

### A. Agentic AI / LLM Engineer JDs

1. **Architected a 7-node LangGraph `StateGraph` agentic travel workflow** (`input_guard → planning → research → evaluation → validation → review → output_guard`) with typed shared state (`TripAgentState`), conditional abort edges, and 6 UI-synced workflow checkpoints—upgrading a single-prompt generator into a deterministic, auditable multi-stage pipeline.
2. **Engineered concurrent multi-source travel research** using Python `asyncio.gather` across flight, accommodation, local transit, Open-Meteo weather, and Tavily web search tools, cutting research fan-out latency while isolating read-only research tools from booking actions via per-node `TOOL_ALLOWLIST` policies.
3. **Built a config-driven multi-LLM failover chain** (`Google Gemini 2.5 Flash` primary → `Groq` fallback) behind a vendor-agnostic `AIProvider` interface with structured JSON schema enforcement (`json_schema` / `json_mode`) and Pydantic v2 coercion (`extra="forbid"`), eliminating single-provider outage failures.
4. **Separated LLM reasoning from deterministic financial and validation logic**, restricting LLMs to natural-language intake, itinerary generation, and chat edits while executing candidate ranking, per-person cost breakdowns, budget variance checks, and policy validation in pure Python for 100% arithmetic accuracy.
5. **Designed a Human-in-the-Loop (HITL) approval gate** (`POST /api/trips/select-options`, `POST /api/trips/approve-booking`) that enforces explicit user sign-off before unlocking booking handoffs, auto-revokes approval when trip options change, and prevents phantom booking confirmations.
6. **Built a conversational trip intake parser (`POST /api/trips/intake`)** that extracts destination, origin, duration, traveler count, budget tier/cap, dates, and style preferences from natural language and dynamically asks structured clarifying questions for missing essentials before launching research.
7. **Implemented stateful conversational itinerary editing** across both stateless drafts and persistent saved trips, preserving selected travel options and re-evaluating cost breakdowns, validation reports, and approval status cohesively on every edit turn.

---

### B. AI Safety, Guardrails & Evals Engineer JDs

8. **Engineered a 4-layer defense-in-depth guardrail framework (`guardrails.py`, ~975 LOC)** spanning Input, Tool, Output, and Action layers—protecting an agentic travel planner against prompt injection, PII leakage, SSRF, tool-budget exhaustion, hallucinated URLs, and unauthorized bookings.
9. **Implemented pre-LLM PII redaction** that detects and masks emails, phone numbers, Luhn-validated payment card numbers, SSNs, and passport identifiers before prompts reach external free-tier LLM APIs, emitting structured audit events without logging raw sensitive data.
10. **Built an untrusted web retrieval quarantine pipeline (`sanitize_untrusted_web_content`)** that strips scripts, HTML tags/comments, and invisible zero-width Unicode characters, blocks non-HTTPS and private/localhost SSRF URLs, and neutralizes indirect prompt injections embedded in fetched Tavily web snippets.
11. **Enforced output truthfulness and URL grounding via an automated `output_guard` LangGraph node**, implementing a 3-tier trust taxonomy (`VERIFIED` / `ESTIMATED` / `HANDOFF`) that downgrades unverified claims lacking live API timestamps, strips ungrounded or malicious URLs, removes premature "booked/charged" hallucinations, and deterministically corrects cost-math drift.
12. **Added per-trip `ToolCallBudget` enforcement and `BookingIdempotencyGuard`**, capping Tavily search credits (`<= 6`/trip) and total tool invocations (`<= 12`/trip) to protect free-tier quotas while rejecting tampered option IDs and preventing duplicate booking approval submissions via deterministic SHA-256 idempotency keys.
13. **Built a 36-test automated pytest verification and adversarial eval suite** (`0.85s` runtime) validating prompt-injection blocking with zero LLM calls, PII scrubbing pre-LLM, SSRF/web-injection quarantine, trust-level downgrading, provider failover, and booking approval idempotency.
14. **Designed a 3-tier agent evaluation strategy and free-tier observability blueprint**, defining deterministic CI gates (`100%` injection defense, source grounding, and booking safety), trajectory/budget checks, and LLM-as-a-Judge + HITL override feedback loops.

---

### C. Backend / Platform / Systems Engineer JDs

15. **Designed and built a 14-endpoint FastAPI backend** with strict Pydantic v2 request/response envelopes (`extra="forbid"`), dependency-injected service boundaries (`orchestrator`, `agent_graph`, `guardrails`, `weather`, `itinerary_store`), and structured JSON operational logging.
16. **Implemented append-only trip versioning and non-destructive restore in PostgreSQL (Supabase)** across `itineraries`, `itinerary_versions`, and `itinerary_messages`, ensuring every chat edit creates an immutable snapshot and restores copy historical versions forward as the new latest version.
17. **Eliminated duplicate trip creation across OAuth redirects and flaky retries** using database-level idempotency via a PostgreSQL partial unique index on `(user_id, client_request_id)` combined with backend JWT auth verification (`SupabaseAuthService`).
18. **Enforced multi-tenant data isolation at the database layer** using PostgreSQL Row-Level Security (RLS) policies scoping all profile, itinerary, version, and chat tables strictly to `auth.uid()`.
19. **Integrated Open-Meteo geocoding and multi-day weather forecasting** into trip planning and validation with normalized Pydantic schemas and graceful degradation (`weather_available=False`) on upstream timeouts.
20. **Architected zero-cost production deployment** across Render (`render.yaml` with `/health` probes), Vercel, and Supabase with strict CORS origin locking, environment-isolated secrets, and cold-start mitigation.

---

### D. Full-Stack & Frontend / Product Engineer JDs

21. **Built the `AgenticBookingHub` React workspace (`1,800+` LOC)** featuring a 3-tab interface (*Timeline*, *Bookings*, *Review & Book*), interactive 6-step LangGraph checkpoint rail, real-time cost/budget ledger, trust-level verification pills, and an explicit HITL approval workflow.
22. **Led a full product and UI rebrand (*Ghumo*) backed by a documented design system (`DESIGN.md`, `PRODUCT.md`)**, replacing dark generic cards with an editorial *"Overland Timetable Folio"* design language using Fraunces typography, tabular monospace pricing, and custom SVG `FlightArc` visualizations.
23. **Engineered resilient React 18 + Vite UX patterns** including route-level code splitting (`React.lazy` + `Suspense`), dedicated skeleton loaders (`ItinerarySkeleton`, `SavedTripsSkeleton`) to mask free-tier backend cold starts, `RouteErrorBoundary` error recovery, and post-OAuth draft auto-save recovery.
24. **Connected end-to-end conversational editing and version history UX** allowing users to refine itineraries via `ChatPanel`, inspect live `WeatherPreview` forecasts, preview historical trip versions, and restore prior snapshots seamlessly.

---

### E. Compact High-Impact Bullets (For Tight 1-Page Resumes — Pick 3–4)

- **LangGraph Agentic Pipeline:** Built a 7-node LangGraph travel-planning agent (FastAPI, Gemini 2.5 Flash → Groq failover, Pydantic v2) that conducts parallel flight/stay/transit/weather research, deterministic cost evaluation, policy validation, and explicit HITL booking approval across 14 REST endpoints.
- **4-Layer AI Guardrails & Evals:** Engineered Input/Tool/Output/Action guardrails (`975` LOC) featuring Luhn-checked pre-LLM PII redaction, prompt-injection & SSRF quarantine for web search results, per-trip tool/credit budgets, URL grounding, trust-level enforcement (`VERIFIED`/`ESTIMATED`/`HANDOFF`), and idempotent booking approvals—verified by 36 automated pytest & adversarial tests.
- **Versioned Persistence & Security:** Implemented Supabase Auth (Google OAuth, magic link) and PostgreSQL persistence with Row-Level Security (RLS), append-only itinerary version history with non-destructive restore, and partial-unique-index idempotent saves.
- **React Agentic Workspace:** Built the React 18 + Vite `AgenticBookingHub` with a 6-step interactive checkpoint rail, live budget/validation ledger, chat-based editing, route-level lazy loading, skeleton loaders, and a documented editorial design system.

---

### F. Short Project Descriptions (Resume Header / Portfolio / LinkedIn)

- **1-Line (Resume Header):**  
  *Guardrailed Agentic AI Trip Planner & Booking Assistant | FastAPI, LangGraph, Gemini/Groq, Supabase, React*
- **2-Line (Portfolio / GitHub):**  
  *Wanderlust (Ghumo) turns natural-language travel briefs into schema-validated, weather-aware itineraries with compared flights, stays, and transit options—protected by a 7-node LangGraph workflow, 4-layer AI guardrails (PII redaction, injection quarantine, URL grounding, tool budgets), explicit human-in-the-loop approval, and append-only Supabase version history.*

---

## 4. Quick JD Mapping Cheat Sheet

| If the JD emphasizes... | Pick Bullets From... |
| :--- | :--- |
| **Agentic AI / LangGraph / LLM Orchestration** | `#1, #2, #3, #4, #5` + `#13` |
| **AI Safety / Guardrails / Red-Teaming / Evals** | `#8, #9, #10, #11, #12, #13, #14` |
| **Backend / API / Python / Postgres** | `#3, #15, #16, #17, #18, #19, #20` |
| **Full-Stack AI Product Engineer** | `#1, #5, #8, #16, #21, #23` |
| **Frontend / Design Systems / React** | `#21, #22, #23, #24` + `#5` |
