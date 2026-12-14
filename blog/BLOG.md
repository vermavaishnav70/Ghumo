# Building Wanderlust: A Guardrailed, Agentic AI Trip Planner with LangGraph, FastAPI and React

*How we turned a one-shot "generate an itinerary" LLM call into a multi-step, auditable agent workflow that researches, evaluates, validates and, only with explicit approval, assists with booking.*

![Wanderlust app overview](images/TripPlaner.png)

---

## 1. Problem Statement

Most AI trip planners are a thin wrapper around a single prompt: *"Plan 5 days in Goa."* This works for a demo, but it breaks down in real use:

| Problem | Why it matters |
|---|---|
| **Unstructured output** | Free-text itineraries cannot be rendered, edited, versioned or diffed reliably. |
| **Hallucinated prices and availability** | An LLM will confidently invent flight fares and hotel rates. Users may act on them. |
| **No research or validation step** | There is no comparison of options against budget, schedule or weather. |
| **Single point of failure** | One provider outage or rate limit breaks the product. |
| **Safety gaps** | Prompt injection, PII leakage (cards, phone numbers) and scope abuse. |
| **No memory** | Users can't save a trip, refine it later or roll back a bad edit. |
| **Unsafe booking** | An agent that can book or pay without a human gate is dangerous. |

Wanderlust (the repo's working name is *AI Trip Booking Automation*) addresses these by treating trip planning as an **agentic workflow with a shared, validated state**, not a single prompt.

## 2. Objectives

1. **Structured generation.** Produce schema-validated, day-by-day itineraries.
2. **Conversational refinement.** Let users edit a draft or a saved trip through chat.
3. **Agentic research.** Discover and compare flights, stays and local transport, and rank them against budget and preferences.
4. **Honest validation.** Recheck costs, schedules and weather. Clearly label anything that can't be verified. Never claim to have booked something.
5. **Human-in-the-loop booking.** Require explicit approval before any booking assistance, with idempotency protection.
6. **Resilience.** Fall back across LLM providers automatically.
7. **Safety.** Add input and output guardrails: PII redaction, prompt-injection detection, scope checks, tool-call budgets and URL grounding.
8. **Persistence.** Accounts, saved trips, append-only version history and restore, protected by row-level security.
9. **Free-tier deployability.** Run on Vercel, Render and Supabase free tiers.

## 3. Technologies Used

| Layer | Technology | Role |
|---|---|---|
| Frontend | **React 18, Vite, React Router** | SPA with route-level code splitting and skeleton loading |
| Auth/DB | **Supabase** (Postgres, Auth, RLS) | Google OAuth, magic-link email, saved trips and versions |
| API | **FastAPI + Pydantic v2** | Typed endpoints, strict request and response validation |
| Orchestration | **LangGraph 1.1** | Stateful agent graph with conditional edges |
| LLM tooling | **LangChain** (`langchain-google-genai`, `langchain-groq`) | Provider adapters |
| LLMs | **Google Gemini** (primary), **Groq** (fallback) | Itinerary generation and edits |
| Data tools | **Open-Meteo** (geocoding and forecast), **Tavily** (optional web search), Rome2Rio-style transit tariffs | Weather and live context |
| Testing | **pytest** | Unit and API tests for graph, guardrails, prompts, weather and saved trips |
| Hosting | **Vercel** (frontend), **Render** (backend, `render.yaml`) | Free-tier deployment |

## 4. System Architecture

```mermaid
flowchart LR
    A["React + Vite Frontend"] --> B["FastAPI API Layer"]
    B --> C["Pydantic Validation"]
    C --> D["TripAgentWorkflow (LangGraph)"]
    D --> E["Provider Chain: Gemini -> Groq"]
    D --> F["Weather Service (Open-Meteo)"]
    D --> T["Travel Tools (Tavily, transit)"]
    B --> G["Supabase Auth + Postgres (RLS)"]
    E --> H["Structured Itinerary"]
    H --> A
    G --> A
```

The design principle is **separation of concerns**:

- **FastAPI routes** (`api/routes/trips.py`, `itineraries.py`) are thin. They validate, authenticate and delegate.
- **Schemas** (`schemas/*.py`) are the contract, with `extra="forbid"` on most models so unexpected fields are rejected.
- **Services** hold all the logic: `agent_graph.py`, `orchestrator.py`, `guardrails.py`, `travel_tools.py`, `weather.py`, `itinerary_store.py`.
- **Providers** (`services/providers/`) hide the LLM vendor behind a common `AIProvider` interface.

## 5. Implementation Approach

### 5.1 The Agent Graph (LangGraph)

The heart of the system is a compiled `StateGraph` over a typed shared state, `TripAgentState`. It carries the request, weather, candidate flights, stays and transport, cost breakdown, validation report, booking state, checkpoints and guardrail events.

```python
class TripAgentState(TypedDict, total=False):
    mode: str                      # "plan" | "edit"
    request: TripPlanRequest
    itinerary_days: list[DayPlan]
    flights: list[FlightOption]
    stays: list[StayOption]
    transport_options: list[TransportOption]
    cost_breakdown: CostBreakdown | None
    validation_report: ValidationReport | None
    booking_state: BookingAssistanceState | None
    checkpoints: list[WorkflowCheckpoint]
    guardrail_events: list[GuardrailEvent]
    tool_budget: ToolCallBudget
    error_message: str | None
```

The nodes map directly to the stages in the product brief (planning, research, evaluation, validation, review):

```python
workflow = StateGraph(TripAgentState)
workflow.add_node("input_guard",  self._input_guard_node)
workflow.add_node("planning",     self._planning_node)
workflow.add_node("research",     self._research_node)
workflow.add_node("evaluation",   self._evaluation_node)
workflow.add_node("validation",   self._validation_node)
workflow.add_node("review",       self._review_node)
workflow.add_node("output_guard", self._output_guard_node)

workflow.add_edge(START, "input_guard")
workflow.add_conditional_edges("input_guard", self._should_continue_after_input_guard,
                               {"planning": "planning", "abort": END})
workflow.add_conditional_edges("planning", self._should_continue_after_planning,
                               {"research": "research", "abort": END})
workflow.add_edge("research", "evaluation")
workflow.add_edge("evaluation", "validation")
workflow.add_edge("validation", "review")
workflow.add_edge("review", "output_guard")
workflow.add_edge("output_guard", END)
```

```mermaid
flowchart TD
    S([START]) --> IG[input_guard]
    IG -- ok --> P[planning]
    IG -- blocked --> X([END: error])
    P -- ok --> R[research]
    P -- all providers failed --> X
    R --> E[evaluation]
    E --> V[validation]
    V --> RV[review]
    RV --> OG[output_guard]
    OG --> Z([END])
```

| Node | Responsibility |
|---|---|
| `input_guard` | Redacts PII, detects prompt injection, checks travel scope, and initialises the tool-call budget. |
| `planning` | Calls the LLM provider chain to produce a structured `DayPlan` list (or applies a chat edit). |
| `research` | Runs `discover_flights`, `discover_stays` and `discover_transport`, plus weather enrichment. |
| `evaluation` | `evaluate_and_rank_options` scores options on cost, fit and preferences, then computes the `CostBreakdown`. |
| `validation` | `validate_trip_options` checks the budget, schedule feasibility and weather, and emits a `ValidationReport`. |
| `review` | Builds the booking-assistance state and a summary for the user. |
| `output_guard` | Sanitises options and enforces URL grounding before anything reaches the client. |

Conditional edges mean a guardrail violation or total provider failure short-circuits to `END` with a clean error rather than letting later stages run on bad state.

### 5.2 Multi-Provider Fallback

The provider chain is built from config, so failover needs no code changes:

```python
def build_provider_chain(settings: Settings) -> list[AIProvider]:
    providers = []
    for name in settings.provider_order:          # PRIMARY_PROVIDER, FALLBACK_PROVIDER
        if name == "gemini" and settings.gemini_api_key:
            providers.append(GeminiProvider(api_key=settings.gemini_api_key,
                                            model_name=settings.gemini_model,
                                            timeout_s=settings.request_timeout_s))
        elif name == "groq" and settings.groq_api_key:
            providers.append(GroqProvider(api_key=settings.groq_api_key,
                                          model_name=settings.groq_model,
                                          timeout_s=settings.request_timeout_s))
    return providers
```

The orchestrator tries providers in order. On timeout, rate-limit or invalid output, it moves to the next. Each response is normalised through `normalize_provider_trip_plan` so downstream code never sees vendor quirks. Responses are returned in a consistent envelope with `TripPlanMeta`, which records which provider served the request.

### 5.3 Guardrails: Defence in Depth

`guardrails.py` is the largest safety surface. It is applied at both ends of the graph.

**Input guards**

- `redact_pii`: strips emails, phone numbers and card numbers (validated with a **Luhn check** to avoid false positives) before any text reaches an LLM.
- `detect_prompt_injection`: pattern-based detection of "ignore previous instructions" style attacks.
- `check_travel_scope`: rejects off-topic abuse of the endpoint.
- `ToolCallBudget`: hard caps on Tavily calls and total tool calls per trip, which bounds cost and prevents runaway agent loops.

**Output guards**

- `sanitize_untrusted_web_content` and `QuarantinedSource`: web snippets are treated as untrusted data, never as instructions.
- `is_safe_public_https_url` and `_is_grounded_url`: only HTTPS public URLs, and only URLs that were actually fetched, may appear in results. This blocks SSRF-style links and hallucinated URLs.
- `_sanitize_option_trust`: downgrades the trust label on any option that can't be verified.

**Booking guards**

- `BookingIdempotencyGuard` and `guard_booking_approval_request`: booking assistance requires an explicit approval request and is idempotent, so a double-click or retry can't trigger it twice.

> **Honesty by design.** In `travel_tools.py`, flight data from web search is explicitly labelled as *context estimates* ("Tavily Web Context + Google Flights Handoff"). It is never presented as verified GDS fares. When no real booking integration is available, the system hands the user off to the provider's page rather than pretending to book.

### 5.4 Weather Enrichment

`weather.py` uses Open-Meteo's geocoding endpoint to resolve the destination, then its forecast endpoint to fetch the trip window. The result is normalised into a Pydantic `weather` schema. It feeds both the UI weather panel (`GET /api/trips/weather`) and the validation node, so an outdoor-heavy day can be flagged when rain is forecast. The service is optional: a `WeatherServiceError` degrades gracefully (`weather_available=False`) instead of failing the plan.

### 5.5 Persistence, Versioning and Idempotency

Saved trips live in Supabase Postgres across three tables:

```sql
create table public.itineraries (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null,
  destination text not null,
  number_of_days integer not null check (number_of_days between 1 and 10),
  budget text not null check (budget in ('Low','Medium','High')),
  source_prompt jsonb not null,
  current_version integer not null default 1,
  client_request_id text,
  ...
);

create table public.itinerary_versions (
  itinerary_id uuid references public.itineraries(id) on delete cascade,
  version_number integer not null check (version_number >= 1),
  itinerary_json jsonb not null,
  unique (itinerary_id, version_number)
);

create table public.itinerary_messages ( ... role text check (role in ('user','assistant')), content text ... );

-- Idempotent saves
create unique index itineraries_user_id_client_request_id_uidx
  on public.itineraries (user_id, client_request_id)
  where client_request_id is not null;
```

Key decisions:

- **Append-only versions.** Every chat edit writes a new `itinerary_versions` row. *Restore* copies an old version forward as a **new latest version** rather than rewriting history, so nothing is ever lost.
- **Idempotent saves.** The client sends a `client_request_id`. The partial unique index means a retried save, such as after a flaky network or an OAuth redirect auto-save, can never create a duplicate trip.
- **Row-level security.** Policies scope every table to `auth.uid()`, so isolation is enforced in the database and not only in application code.
- **Auth.** The backend verifies the Supabase JWT (`services/auth.py`) and passes the user identity to the store.

### 5.6 API Surface

| Endpoint | Purpose |
|---|---|
| `POST /api/trips/plan` | Generate a structured itinerary (runs the full graph) |
| `POST /api/trips/edit` | Stateless chat edit of a draft |
| `GET /api/trips/weather` | Normalised forecast for the trip window |
| `GET /api/trips/providers` | Which providers are configured |
| `POST /api/itineraries` | Save a draft (idempotent) |
| `GET /api/itineraries` / `/:id` | List and read saved trips |
| `POST /api/itineraries/:id/edit` | Persistent chat edit (new version) |
| `GET /api/itineraries/:id/versions/:n` | Preview a version |
| `POST /api/itineraries/:id/versions/:n/restore` | Restore as a new latest version |
| `DELETE /api/itineraries/:id` | Delete |

### 5.7 Frontend

The React app is organised by screen: `MainScreen` (trip brief), `ItineraryScreen`, `ChatPanel`, `WeatherPreview`, `SavedTripsScreen`, `AgenticBookingHub`, `AuthPrompt` and `TicketScreen`. Engineering highlights:

- **Route-level code splitting** (`React.lazy` with Suspense) and **skeleton loaders** for perceived performance on a cold free-tier backend.
- **Auth-redirect recovery.** A draft is auto-saved after the Google OAuth round-trip, so users don't lose their work.
- A **route error boundary** and dedicated error and 404 screens.
- A documented design system (`DESIGN.md`, `PRODUCT.md`) keeping the UI consistent.

![Wanderlust ticket-style UI](images/tripPlanerr.png)

<p align="center"><img src="images/AI-Trip-Planner.png" alt="Mobile view" width="260"></p>

## 6. Testing

The backend has a pytest suite targeting the risky parts:

| Test file | Covers |
|---|---|
| `test_agent_graph.py` | Node ordering, abort paths, state flow |
| `test_guardrails.py` | PII redaction, injection detection, budgets, URL grounding |
| `test_orchestrator.py` | Provider fallback and error envelopes |
| `test_prompts.py` | Prompt construction |
| `test_weather.py` | Geocoding and forecast normalisation, failure handling |
| `test_api.py`, `test_saved_itineraries_api.py` | Endpoint contracts, auth, idempotency, versioning |

```bash
. .venv313/bin/activate
cd backend && pytest
```

## 7. Deployment

```yaml
# render.yaml
services:
  - type: web
    name: wanderlust-backend
    runtime: python
    plan: free
    buildCommand: pip install -r backend/requirements.txt
    startCommand: cd backend && uvicorn app.main:app --host 0.0.0.0 --port $PORT
    healthCheckPath: /health
    envVars:
      - { key: PRIMARY_PROVIDER, value: gemini }
      - { key: FALLBACK_PROVIDER, value: groq }
      - { key: REQUEST_TIMEOUT_S, value: "35" }
      - { key: GEMINI_API_KEY, sync: false }   # secrets are never committed
```

The frontend deploys to Vercel and talks to the backend through `VITE_API_BASE_URL`. CORS is locked to the production origin. The free Render tier sleeps when idle, so the UI uses skeletons and the README tells users to expect a short cold start.

## 8. Challenges and Lessons Learned

- **LLMs return "almost-valid" JSON.** Strict Pydantic models plus a normalisation layer turned flaky output into a reliable contract.
- **Trust labelling matters more than cleverness.** It is better to say "estimate, verify on provider site" than to display a convincing fake fare.
- **Agents need budgets.** Without `ToolCallBudget`, a search-enabled agent can burn through free-tier quota quickly.
- **Idempotency is a UX feature.** OAuth redirects and retries make duplicate saves common, and a unique index solved this more simply than client-side locks.
- **Append-only history is cheap and removes fear.** Users edit more freely when restore always exists.

## 9. Key Outcomes

| Objective | Outcome |
|---|---|
| Structured itineraries | Schema-validated `TripPlanData` rendered consistently in the UI |
| Agentic workflow | 7-node LangGraph pipeline: guard, plan, research, evaluate, validate, review, guard |
| Resilience | Config-driven Gemini to Groq failover |
| Safety | PII redaction (Luhn-checked), injection detection, scope checks, URL grounding, tool budgets |
| Honest booking | Approval-gated, idempotent, and clear about what is unverified |
| Persistence | Saved trips with version history, preview and restore, protected by RLS |
| Cost | Runs entirely on free tiers (Vercel, Render, Supabase, Gemini, Groq, Open-Meteo) |
| Quality | Pytest coverage across graph, guardrails, orchestrator, weather and API |

## 10. What's Next

- Integrate an authorised flight and hotel API (for example Duffel or Amadeus) to replace estimate-based options with verified, bookable offers.
- Stream node-by-node progress to the UI using LangGraph streaming and SSE.
- Add a persistent LangGraph checkpointer to resume interrupted workflows.
- Add evals, such as an LLM-as-judge for itinerary quality, to the CI pipeline.
- Support collaborative trips and multi-city routing.

## Conclusion

Wanderlust shows that the difference between a chatbot demo and a trustworthy AI product is the scaffolding around the model: typed state, staged agents, guardrails, honest validation, human approval, versioned persistence and graceful failure. The LLM is one node in the graph, and the engineering around it is what makes the product reliable.

---

*Source: `backend/app/services/agent_graph.py`, `guardrails.py`, `travel_tools.py`, `supabase/schema.sql`. Stack: React · Vite · FastAPI · LangGraph · LangChain · Gemini · Groq · Supabase.*
