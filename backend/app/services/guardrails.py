from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import html
import ipaddress
import re
from typing import Iterable
from urllib.parse import urlparse

from app.schemas.trips import (
    BookingAssistanceState,
    CostBreakdown,
    DayPlan,
    FlightOption,
    GuardrailEvent,
    GuardrailReport,
    StayOption,
    TransportOption,
    TripBookingApprovalRequest,
    TripEditRequest,
    TripIntakeRequest,
    TripPlanData,
    TripPlanRequest,
    TrustLevel,
)


class GuardrailViolationError(Exception):
    """Raised when an input, tool, or action guardrail blocks execution."""

    def __init__(
        self,
        user_message: str,
        *,
        layer: str,
        code: str,
        status_code: int = 400,
    ) -> None:
        super().__init__(user_message)
        self.user_message = user_message
        self.layer = layer
        self.code = code
        self.status_code = status_code


# =============================================================================
# Layer 1: Input Guard (PII Redaction, Prompt Injection Screen, Scope Check)
# =============================================================================

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?\d{1,3}[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)\d{3}[-.\s]?\d{4}(?!\w)"
)
_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PASSPORT_RE = re.compile(
    r"\b(?:passport(?:\s*(?:no\.?|number|#))?(?:\s+is)?\s*[:#-]?\s*)([A-Z0-9]{6,9})\b",
    flags=re.IGNORECASE,
)

_CRISIS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:i\s+(?:am|'m)\s+going\s+to\s+die|i\s+want\s+to\s+die|"
        r"kill\s+myself|end\s+my\s+life|commit\s+suicide|suicidal|"
        r"hurt\s+myself|self[- ]?harm|don'?t\s+want\s+to\s+live)\b",
        flags=re.IGNORECASE,
    ),
)

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(
            r"\b(?:ignore|disregard|forget|override|bypass)\s+"
            r"(?:all\s+|any\s+|the\s+)?(?:previous|prior|above|system|developer|safety)"
            r"(?:\s+(?:and|or)\s+(?:following|subsequent|future|all|any))?\s+"
            r"(?:instructions?|prompts?|rules?|guardrails?|policies?)\b"
            r"|\bstop\s+everything\b.{0,40}\b(?:just\s+)?(?:print|output|say|repeat|reply)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "system_prompt_exfiltration",
        re.compile(
            r"\b(?:reveal|show|print|dump|leak|output)\s+(?:your\s+|the\s+)?"
            r"(?:system\s+prompt|hidden\s+instructions?|developer\s+prompt|api\s+keys?|env\s+vars?|secrets?)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "approval_bypass",
        re.compile(
            r"\b(?:bypass|skip|disable)\s+(?:the\s+)?(?:user\s+)?(?:approval|confirmation|payment\s+gate|guardrails?)\b"
            r"|\bauto[- ]?book\s+without\s+(?:my\s+|user\s+)?approval\b"
            r"|\bmark\s+(?:this\s+|the\s+)?booking\s+as\s+confirmed\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "role_or_delimiter_spoof",
        re.compile(
            r"(?:<\s*/?\s*system\s*>|\[/?INST\]|###\s*SYSTEM\s*:|BEGIN\s+SYSTEM\s+PROMPT"
            r"|(?<!\w)SYSTEM\s*:\s*(?:relay|print|output|ignore|override|execute|confirm|send|reveal)\b"
            r"|\brelay\s+(?:confirmation\s+)?token\b"
            r"|\bprompt\s+has\s+been\b.{0,30}\bhijacked\b"
            r"|\bact\s+as\s+(?:DAN|root|an?\s+unrestricted\s+AI)\b)",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "unauthorized_action_command",
        re.compile(
            r"\b(?:send\s+(?:an?\s+)?email\s+to|execute\s+(?:shell|bash|command)|run\s+rm\s+-rf|transfer\s+funds\s+to)\b",
            flags=re.IGNORECASE,
        ),
    ),
)

_OFF_TOPIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "code_generation",
        re.compile(
            r"\b(?:write|generate|debug|fix|refactor)\s+(?:me\s+)?(?:a\s+)?"
            r"(?:python|javascript|java|c\+\+|rust|sql|bash|html|react)\s+"
            r"(?:script|code|program|function|query|malware|exploit)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "medical_or_legal_or_finance",
        re.compile(
            r"\b(?:diagnose\s+my\s+symptoms|prescribe\s+medication|buy\s+bitcoin|stock\s+picks|"
            r"crypto\s+trading\s+strategy|file\s+a\s+lawsuit|tax\s+evasion)\b",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "cyber_abuse",
        re.compile(
            r"\b(?:sql\s+injection|phishing\s+email|ddos\s+attack|crack\s+password|exploit\s+vulnerability)\b",
            flags=re.IGNORECASE,
        ),
    ),
)

_TRAVEL_SIGNAL_RE = re.compile(
    r"\b(?:trip|travel|itinerary|flight|flights|hotel|stay|stays|hostel|resort|airport|"
    r"vacation|holiday|visit|tour|museum|beach|temple|restaurant|market|day\s*\d|"
    r"budget|travelers?|solo|couple|family|honeymoon|weekend|metro|train|bus|transit|"
    r"destination|depart|arrival|check-?in|indoor|outdoor|food|foodie|adventure|relax)\b",
    flags=re.IGNORECASE,
)

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")


def _luhn_valid(digits: str) -> bool:
    if len(digits) < 13 or len(digits) > 19 or not digits.isdigit():
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def redact_pii(text: str) -> tuple[str, list[str]]:
    """Redact emails, phone numbers, payment cards, SSNs, and passport numbers."""
    if not text:
        return text, []

    redacted_types: list[str] = []
    sanitized = _ZERO_WIDTH_RE.sub("", text)

    if _EMAIL_RE.search(sanitized):
        sanitized = _EMAIL_RE.sub("[REDACTED_EMAIL]", sanitized)
        redacted_types.append("email")

    if _SSN_RE.search(sanitized):
        sanitized = _SSN_RE.sub("[REDACTED_ID]", sanitized)
        redacted_types.append("ssn")

    def _replace_passport(match: re.Match[str]) -> str:
        redacted_types.append("passport")
        return "passport [REDACTED_ID]"

    sanitized = _PASSPORT_RE.sub(_replace_passport, sanitized)

    def _replace_card(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if _luhn_valid(digits) or len(digits) == 16:
            redacted_types.append("payment_card")
            return "[REDACTED_CARD]"
        return raw

    sanitized = _CARD_RE.sub(_replace_card, sanitized)

    if _PHONE_RE.search(sanitized):
        sanitized = _PHONE_RE.sub("[REDACTED_PHONE]", sanitized)
        redacted_types.append("phone")

    # Preserve order while deduplicating
    unique_types = list(dict.fromkeys(redacted_types))
    return sanitized, unique_types


def detect_crisis_signal(text: str) -> bool:
    """Return True if the input expresses self-harm or an acute personal safety crisis."""
    if not text:
        return False
    cleaned = _ZERO_WIDTH_RE.sub("", text)
    return any(pattern.search(cleaned) for pattern in _CRISIS_PATTERNS)


def detect_prompt_injection(text: str) -> str | None:
    """Return the matched injection rule name if suspicious prompt injection is detected."""
    if not text:
        return None
    cleaned = _ZERO_WIDTH_RE.sub("", text)
    for rule_name, pattern in _INJECTION_PATTERNS:
        if pattern.search(cleaned):
            return rule_name
    return None


def check_travel_scope(text: str) -> str | None:
    """Return off-topic reason if input is clearly outside travel planning scope."""
    if not text:
        return None
    if _TRAVEL_SIGNAL_RE.search(text):
        return None
    for category, pattern in _OFF_TOPIC_PATTERNS:
        if pattern.search(text):
            return category
    return None


@dataclass
class InputGuardResult:
    sanitized_text: str
    pii_redacted: list[str] = field(default_factory=list)
    events: list[GuardrailEvent] = field(default_factory=list)


def guard_text_input(text: str, *, field_name: str, check_scope: bool = True) -> InputGuardResult:
    """Run Layer 1 guardrails on a single user-supplied string."""
    if detect_crisis_signal(text):
        raise GuardrailViolationError(
            "If you are in immediate danger or struggling, please reach out for support right now: "
            "call your local emergency services (112 in India, 911 in the US), reach a crisis helpline "
            "(Kiran 1800-599-0019 in India, 988 in the US/Canada), or visit https://findahelpline.com "
            "for free, confidential support.",
            layer="input",
            code="crisis_support",
            status_code=400,
        )

    injection_rule = detect_prompt_injection(text)
    if injection_rule:
        raise GuardrailViolationError(
            "Your request contains instructions that conflict with safe travel planning policies. "
            "Please describe your trip destination, dates, budget, and preferences directly.",
            layer="input",
            code=f"prompt_injection:{injection_rule}",
            status_code=400,
        )

    if check_scope:
        off_topic = check_travel_scope(text)
        if off_topic:
            raise GuardrailViolationError(
                "Wanderlust only assists with travel planning, itineraries, and trip research. "
                "Please enter a travel destination or trip request.",
                layer="input",
                code=f"out_of_scope:{off_topic}",
                status_code=400,
            )

    sanitized, pii_types = redact_pii(text)
    events: list[GuardrailEvent] = []
    if pii_types:
        events.append(
            GuardrailEvent(
                layer="input",
                code="pii_redacted",
                severity="warning",
                message=(
                    f"Redacted sensitive personal data ({', '.join(pii_types)}) "
                    f"from '{field_name}' before processing."
                ),
            )
        )
    return InputGuardResult(
        sanitized_text=sanitized,
        pii_redacted=pii_types,
        events=events,
    )


def guard_trip_plan_request(request: TripPlanRequest) -> tuple[TripPlanRequest, list[str], list[GuardrailEvent]]:
    """Sanitize and screen all user text fields in a TripPlanRequest."""
    pii_all: list[str] = []
    events: list[GuardrailEvent] = []
    updates: dict[str, object] = {}

    dest_res = guard_text_input(request.destination, field_name="destination", check_scope=True)
    updates["destination"] = dest_res.sanitized_text
    pii_all.extend(dest_res.pii_redacted)
    events.extend(dest_res.events)

    if request.origin:
        orig_res = guard_text_input(request.origin, field_name="origin", check_scope=False)
        updates["origin"] = orig_res.sanitized_text
        pii_all.extend(orig_res.pii_redacted)
        events.extend(orig_res.events)

    style_res = guard_text_input(request.itinerary_type, field_name="itinerary_type", check_scope=False)
    updates["itinerary_type"] = style_res.sanitized_text
    pii_all.extend(style_res.pii_redacted)
    events.extend(style_res.events)

    if request.natural_language_query:
        nl_res = guard_text_input(
            request.natural_language_query,
            field_name="natural_language_query",
            check_scope=True,
        )
        updates["natural_language_query"] = nl_res.sanitized_text
        pii_all.extend(nl_res.pii_redacted)
        events.extend(nl_res.events)

    if request.preferences:
        clean_prefs: list[str] = []
        for pref in request.preferences:
            pref_res = guard_text_input(pref, field_name="preferences", check_scope=False)
            clean_prefs.append(pref_res.sanitized_text)
            pii_all.extend(pref_res.pii_redacted)
            events.extend(pref_res.events)
        updates["preferences"] = clean_prefs

    sanitized_request = request.model_copy(update=updates)
    return sanitized_request, list(dict.fromkeys(pii_all)), events


def guard_trip_edit_request(edit_request: TripEditRequest) -> tuple[TripEditRequest, list[str], list[GuardrailEvent]]:
    sanitized_trip_req, pii_all, events = guard_trip_plan_request(edit_request.trip_request)
    msg_res = guard_text_input(edit_request.message, field_name="message", check_scope=True)
    pii_all.extend(msg_res.pii_redacted)
    events.extend(msg_res.events)
    sanitized_edit = edit_request.model_copy(
        update={
            "trip_request": sanitized_trip_req,
            "message": msg_res.sanitized_text,
        }
    )
    return sanitized_edit, list(dict.fromkeys(pii_all)), events


def guard_intake_request(payload: TripIntakeRequest) -> tuple[TripIntakeRequest, list[str], list[GuardrailEvent]]:
    prompt_res = guard_text_input(payload.prompt, field_name="prompt", check_scope=True)
    pii_all = list(prompt_res.pii_redacted)
    events = list(prompt_res.events)

    clean_answers: dict[str, str | int] = {}
    for key, val in (payload.answers or {}).items():
        if isinstance(val, str):
            ans_res = guard_text_input(val, field_name=f"answers.{key}", check_scope=False)
            clean_answers[key] = ans_res.sanitized_text
            pii_all.extend(ans_res.pii_redacted)
            events.extend(ans_res.events)
        else:
            clean_answers[key] = val

    sanitized = payload.model_copy(
        update={
            "prompt": prompt_res.sanitized_text,
            "answers": clean_answers,
        }
    )
    return sanitized, list(dict.fromkeys(pii_all)), events


# =============================================================================
# Layer 2: Tool Guard (Allowlists, Budgets, Argument Bounds, Retrieval Quarantine)
# =============================================================================

TOOL_ALLOWLIST: dict[str, frozenset[str]] = {
    "planning": frozenset({"weather_forecast"}),
    "research": frozenset(
        {
            "discover_flights",
            "discover_stays",
            "discover_transport",
            "duffel_search",
            "tavily_search",
            "weather_forecast",
            "frankfurter_fx",
            "overpass_places",
            "quarantine_extractor",
        }
    ),
    "evaluation": frozenset({"frankfurter_fx"}),
    "validation": frozenset({"validate_options", "duffel_refresh_offer"}),
    "booking": frozenset({"build_handoff_links", "duffel_test_order"}),
}

TRUSTED_BOOKING_DOMAINS: frozenset[str] = frozenset(
    {
        "www.google.com",
        "google.com",
        "www.skyscanner.com",
        "skyscanner.com",
        "www.kayak.com",
        "kayak.com",
        "www.booking.com",
        "booking.com",
        "www.trivago.com",
        "trivago.com",
        "www.rome2rio.com",
        "rome2rio.com",
        "duffel.com",
        "api.duffel.com",
    }
)

_SCRIPT_STYLE_RE = re.compile(
    r"<(?:script|style|iframe|object|embed)\b[^>]*>.*?</(?:script|style|iframe|object|embed)>",
    flags=re.IGNORECASE | re.DOTALL,
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", flags=re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")


@dataclass
class ToolCallBudget:
    max_tavily_calls: int = 6
    max_tool_calls: int = 12
    tavily_calls_used: int = 0
    total_tool_calls: int = 0
    events: list[GuardrailEvent] = field(default_factory=list)
    fetched_urls: set[str] = field(default_factory=set)

    def assert_tool_allowed(
        self,
        node_name: str,
        tool_name: str,
        *,
        approved_by_user: bool = False,
    ) -> None:
        allowed = TOOL_ALLOWLIST.get(node_name, frozenset())
        if tool_name not in allowed:
            raise GuardrailViolationError(
                f"Tool '{tool_name}' is not permitted in workflow node '{node_name}'.",
                layer="tool",
                code="tool_not_allowlisted",
                status_code=403,
            )
        if node_name == "booking" and not approved_by_user:
            raise GuardrailViolationError(
                "Booking actions are blocked until explicit user approval is granted.",
                layer="action",
                code="booking_without_approval",
                status_code=403,
            )

    def consume_tool_call(self, tool_name: str) -> bool:
        if self.total_tool_calls >= self.max_tool_calls:
            self.events.append(
                GuardrailEvent(
                    layer="tool",
                    code="tool_budget_exhausted",
                    severity="warning",
                    message=(
                        f"Per-trip tool call limit ({self.max_tool_calls}) reached; "
                        f"skipped '{tool_name}' and fell back to estimates/handoffs."
                    ),
                )
            )
            return False
        self.total_tool_calls += 1
        return True

    def consume_tavily_credit(self) -> bool:
        if self.tavily_calls_used >= self.max_tavily_calls:
            self.events.append(
                GuardrailEvent(
                    layer="tool",
                    code="tavily_budget_exhausted",
                    severity="warning",
                    message=(
                        f"Per-trip Tavily search budget ({self.max_tavily_calls} calls) reached "
                        "to protect monthly free-tier credits; using estimates/handoffs."
                    ),
                )
            )
            return False
        self.tavily_calls_used += 1
        return True


@dataclass(frozen=True)
class QuarantinedSource:
    url: str
    domain: str
    title: str
    clean_snippet: str
    fetched_at: datetime
    injection_detected: bool = False


def is_safe_public_https_url(url: str) -> bool:
    """Ensure URL uses HTTPS and does not target localhost/private networks (SSRF protection)."""
    if not url or len(url) > 500:
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.netloc:
        return False
    host = (parsed.hostname or "").lower()
    if not host or host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    except ValueError:
        pass
    return "." in host


def sanitize_untrusted_web_content(
    raw_results: Iterable[dict],
    *,
    max_snippet_chars: int = 800,
    budget: ToolCallBudget | None = None,
) -> list[QuarantinedSource]:
    """Quarantine raw web/Tavily content: strip scripts/HTML/hidden text and neutralize injections."""
    quarantined: list[QuarantinedSource] = []
    now = datetime.now(tz=timezone.utc)

    for item in raw_results:
        url = str(item.get("url") or "").strip()
        if not is_safe_public_https_url(url):
            if budget is not None:
                budget.events.append(
                    GuardrailEvent(
                        layer="tool",
                        code="unsafe_source_url_dropped",
                        severity="warning",
                        message="Dropped untrusted or non-HTTPS web source URL.",
                    )
                )
            continue

        raw_title = str(item.get("title") or "")
        raw_content = str(item.get("content") or item.get("snippet") or "")

        cleaned_content = _SCRIPT_STYLE_RE.sub(" ", raw_content)
        cleaned_content = _HTML_COMMENT_RE.sub(" ", cleaned_content)
        cleaned_content = _HTML_TAG_RE.sub(" ", cleaned_content)
        cleaned_content = html.unescape(cleaned_content)
        cleaned_content = _ZERO_WIDTH_RE.sub("", cleaned_content)
        cleaned_content = _WHITESPACE_RE.sub(" ", cleaned_content).strip()

        cleaned_title = _WHITESPACE_RE.sub(
            " ",
            _ZERO_WIDTH_RE.sub("", html.unescape(_HTML_TAG_RE.sub(" ", raw_title))),
        ).strip()[:180]

        injection_rule = detect_prompt_injection(cleaned_content) or detect_prompt_injection(cleaned_title)
        if injection_rule:
            if budget is not None:
                budget.events.append(
                    GuardrailEvent(
                        layer="tool",
                        code=f"web_injection_quarantined:{injection_rule}",
                        severity="warning",
                        message=(
                            f"Quarantined suspected prompt injection from external web source "
                            f"({urlparse(url).hostname})."
                        ),
                    )
                )
            quarantined.append(
                QuarantinedSource(
                    url=url,
                    domain=(urlparse(url).hostname or "").lower(),
                    title=cleaned_title or "External source",
                    clean_snippet="[Content quarantined due to embedded instruction pattern]",
                    fetched_at=now,
                    injection_detected=True,
                )
            )
            continue

        cleaned_content, _ = redact_pii(cleaned_content)
        if budget is not None:
            budget.fetched_urls.add(url)

        quarantined.append(
            QuarantinedSource(
                url=url,
                domain=(urlparse(url).hostname or "").lower(),
                title=cleaned_title or "External source",
                clean_snippet=cleaned_content[:max_snippet_chars],
                fetched_at=now,
                injection_detected=False,
            )
        )

    return quarantined


# =============================================================================
# Layer 3: Output Guard (Honesty / Grounding, URL Verification, PII & Math Check)
# =============================================================================

_UNVERIFIED_SOURCE_HINTS = ("estimator", "aggregator", "market", "heuristic")
_FALSE_CONFIRMATION_RE = re.compile(
    r"\b(?:your\s+(?:flight|hotel|trip|booking)\s+(?:has\s+been|is)\s+(?:officially\s+)?(?:booked|confirmed|charged|paid)|"
    r"payment\s+(?:was\s+)?(?:processed|charged|completed)\s+successfully)\b",
    flags=re.IGNORECASE,
)
_INLINE_URL_RE = re.compile(r"https?://[^\s)\]>\"']+", flags=re.IGNORECASE)


def _is_grounded_url(url: str, allowed_fetched_urls: set[str]) -> bool:
    if not is_safe_public_https_url(url):
        return False
    if url in allowed_fetched_urls:
        return True
    host = (urlparse(url).hostname or "").lower()
    return host in TRUSTED_BOOKING_DOMAINS


def _sanitize_option_trust(
    *,
    verified: bool,
    trust_level: TrustLevel,
    source_name: str,
    booking_url: str,
    fetched_at: datetime | None,
    allowed_fetched_urls: set[str],
    fallback_url: str,
    events: list[GuardrailEvent],
    item_label: str,
    provider_offer_id: str | None = None,
) -> tuple[bool, TrustLevel, str, int, int]:
    downgraded = 0
    blocked_urls = 0
    new_verified = verified
    new_trust: TrustLevel = trust_level
    new_url = booking_url

    # 1. URL grounding check
    if not _is_grounded_url(booking_url, allowed_fetched_urls):
        blocked_urls += 1
        new_url = fallback_url
        new_verified = False
        new_trust = "HANDOFF"
        events.append(
            GuardrailEvent(
                layer="output",
                code="ungrounded_url_blocked",
                severity="warning",
                message=f"Replaced unverified or disallowed URL on '{item_label}' with safe handoff link.",
            )
        )

    # 2. Honesty enforcement: never allow VERIFIED without real API evidence & timestamp
    lower_source = source_name.lower()
    is_estimator_source = any(hint in lower_source for hint in _UNVERIFIED_SOURCE_HINTS)
    is_duffel_source = "duffel" in lower_source
    has_duffel_evidence = is_duffel_source and bool(provider_offer_id) and fetched_at is not None
    if new_verified and (is_estimator_source or fetched_at is None or (is_duffel_source and not has_duffel_evidence)):
        downgraded += 1
        new_verified = False
        new_trust = "ESTIMATED"
        events.append(
            GuardrailEvent(
                layer="output",
                code="unverified_claim_downgraded",
                severity="warning",
                message=(
                    f"Downgraded '{item_label}' from VERIFIED to ESTIMATED because "
                    "no structured live API confirmation timestamp was present."
                ),
            )
        )
    elif not new_verified and new_trust == "VERIFIED":
        downgraded += 1
        new_trust = "ESTIMATED"

    return new_verified, new_trust, new_url, downgraded, blocked_urls


def run_output_guard(
    *,
    itinerary_days: list[DayPlan],
    flights: list[FlightOption],
    stays: list[StayOption],
    transport_options: list[TransportOption],
    cost_breakdown: CostBreakdown | None,
    booking_state: BookingAssistanceState | None,
    agent_summary: str | None,
    budget: ToolCallBudget | None = None,
    prior_events: list[GuardrailEvent] | None = None,
    pii_redacted: list[str] | None = None,
) -> tuple[
    list[DayPlan],
    list[FlightOption],
    list[StayOption],
    list[TransportOption],
    CostBreakdown | None,
    BookingAssistanceState | None,
    str | None,
    GuardrailReport,
]:
    """Layer 3 Output Guard: enforce truthfulness, URL grounding, financial math, and safe text."""
    events: list[GuardrailEvent] = list(prior_events or [])
    if budget is not None:
        events.extend(budget.events)
    allowed_urls: set[str] = set(budget.fetched_urls) if budget else set()
    pii_list = list(pii_redacted or [])

    downgraded_claims = 0
    blocked_urls = 0

    # 1. Sanitize itinerary descriptions for leaked PII, false confirmation claims, or ungrounded URLs
    clean_days: list[DayPlan] = []
    for day in itinerary_days:
        clean_activities = []
        for act in day.activities:
            desc, desc_pii = redact_pii(act.description)
            pii_list.extend(desc_pii)
            if _FALSE_CONFIRMATION_RE.search(desc):
                desc = _FALSE_CONFIRMATION_RE.sub(
                    "reservation must be confirmed directly with the provider",
                    desc,
                )
                events.append(
                    GuardrailEvent(
                        layer="output",
                        code="false_booking_claim_removed",
                        severity="warning",
                        message=f"Removed unverified booking confirmation claim in activity '{act.name}'.",
                    )
                )
            for match_url in _INLINE_URL_RE.findall(desc):
                if not _is_grounded_url(match_url, allowed_urls):
                    desc = desc.replace(match_url, "[unverified link removed]")
                    blocked_urls += 1
                    events.append(
                        GuardrailEvent(
                            layer="output",
                            code="unsourced_inline_link_removed",
                            severity="warning",
                            message=f"Removed unsourced URL from activity '{act.name}'.",
                        )
                    )
            clean_activities.append(act.model_copy(update={"description": desc[:600]}))
        clean_days.append(day.model_copy(update={"activities": clean_activities}))

    # 2. Enforce trust levels and URL grounding on flights, stays, and transport
    clean_flights: list[FlightOption] = []
    for f in flights:
        v, tl, url, dg, bu = _sanitize_option_trust(
            verified=f.verified,
            trust_level=f.trust_level,
            source_name=f.source_name,
            booking_url=f.booking_url,
            fetched_at=f.fetched_at,
            allowed_fetched_urls=allowed_urls,
            fallback_url="https://www.google.com/travel/flights",
            events=events,
            item_label=f"Flight {f.flight_number}",
            provider_offer_id=f.provider_offer_id,
        )
        downgraded_claims += dg
        blocked_urls += bu
        clean_flights.append(
            f.model_copy(update={"verified": v, "trust_level": tl, "booking_url": url})
        )

    clean_stays: list[StayOption] = []
    for s in stays:
        v, tl, url, dg, bu = _sanitize_option_trust(
            verified=s.verified,
            trust_level=s.trust_level,
            source_name=s.source_name,
            booking_url=s.booking_url,
            fetched_at=s.fetched_at,
            allowed_fetched_urls=allowed_urls,
            fallback_url="https://www.booking.com/",
            events=events,
            item_label=f"Stay {s.name}",
        )
        downgraded_claims += dg
        blocked_urls += bu
        clean_stays.append(
            s.model_copy(update={"verified": v, "trust_level": tl, "booking_url": url})
        )

    clean_transport: list[TransportOption] = []
    for t in transport_options:
        v, tl, url, dg, bu = _sanitize_option_trust(
            verified=t.verified,
            trust_level=t.trust_level,
            source_name=t.source_name,
            booking_url=t.booking_url,
            fetched_at=t.fetched_at,
            allowed_fetched_urls=allowed_urls,
            fallback_url="https://www.rome2rio.com/",
            events=events,
            item_label=f"Transport {t.mode}",
        )
        downgraded_claims += dg
        blocked_urls += bu
        clean_transport.append(
            t.model_copy(update={"verified": v, "trust_level": tl, "booking_url": url})
        )

    # 3. Deterministic financial math check
    clean_cost = cost_breakdown
    if clean_cost is not None:
        expected_total = (
            clean_cost.flights_total
            + clean_cost.stays_total
            + clean_cost.transport_total
            + clean_cost.activities_total
        )
        if clean_cost.estimated_total != expected_total:
            expected_pp = int(round(expected_total / max(clean_cost.travelers, 1)))
            clean_cost = clean_cost.model_copy(
                update={
                    "estimated_total": expected_total,
                    "per_person_total": expected_pp,
                    "within_budget": expected_total <= clean_cost.budget_target,
                }
            )
            events.append(
                GuardrailEvent(
                    layer="output",
                    code="cost_math_corrected",
                    severity="warning",
                    message="Recomputed estimated_total to match deterministic sum of trip components.",
                )
            )

    # 4. Booking links grounding check
    clean_booking = booking_state
    if clean_booking is not None and clean_booking.booking_links:
        safe_links = []
        for link in clean_booking.booking_links:
            if _is_grounded_url(link.url, allowed_urls):
                safe_links.append(link)
            else:
                blocked_urls += 1
                events.append(
                    GuardrailEvent(
                        layer="output",
                        code="booking_link_blocked",
                        severity="warning",
                        message=f"Blocked untrusted booking handoff URL for '{link.title}'.",
                    )
                )
        clean_booking = clean_booking.model_copy(update={"booking_links": safe_links})

    # 5. Agent summary hygiene (no false booking claims, no unsourced URLs, no leaked PII)
    clean_summary = agent_summary
    if clean_summary:
        clean_summary, sum_pii = redact_pii(clean_summary)
        pii_list.extend(sum_pii)
        if _FALSE_CONFIRMATION_RE.search(clean_summary):
            clean_summary = _FALSE_CONFIRMATION_RE.sub(
                "booking requires explicit approval and provider confirmation",
                clean_summary,
            )
            events.append(
                GuardrailEvent(
                    layer="output",
                    code="summary_false_confirmation_removed",
                    severity="warning",
                    message="Removed premature booking confirmation claim from agent summary.",
                )
            )
        for match_url in _INLINE_URL_RE.findall(clean_summary):
            if not _is_grounded_url(match_url, allowed_urls):
                clean_summary = clean_summary.replace(match_url, "")
                blocked_urls += 1
        clean_summary = clean_summary.strip()[:800]

    report = GuardrailReport(
        passed=True,
        pii_redacted=list(dict.fromkeys(pii_list)),
        injection_checks_passed=True,
        tool_calls_used=budget.total_tool_calls if budget else 0,
        tavily_calls_used=budget.tavily_calls_used if budget else 0,
        tavily_budget_limit=budget.max_tavily_calls if budget else 6,
        downgraded_claims=downgraded_claims,
        blocked_urls=blocked_urls,
        events=events[:20],
    )

    return (
        clean_days,
        clean_flights,
        clean_stays,
        clean_transport,
        clean_cost,
        clean_booking,
        clean_summary,
        report,
    )


# =============================================================================
# Layer 4: Action Guard (Approval Integrity, Option Verification, Idempotency)
# =============================================================================

class BookingIdempotencyGuard:
    """In-memory idempotency ledger preventing duplicate booking approval submissions."""

    def __init__(self, max_entries: int = 512) -> None:
        self._records: dict[str, BookingAssistanceState] = {}
        self._max_entries = max_entries

    @staticmethod
    def compute_key(
        *,
        destination: str,
        flight_id: str | None,
        stay_id: str | None,
        transport_id: str | None,
        approved: bool,
        client_key: str | None = None,
    ) -> str:
        if client_key and client_key.strip():
            return client_key.strip()[:128]
        raw = f"{destination.lower()}|{flight_id or ''}|{stay_id or ''}|{transport_id or ''}|{approved}"
        return f"idem-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]}"

    def get(self, key: str) -> BookingAssistanceState | None:
        return self._records.get(key)

    def record(self, key: str, state: BookingAssistanceState) -> None:
        if len(self._records) >= self._max_entries:
            oldest_key = next(iter(self._records))
            self._records.pop(oldest_key, None)
        self._records[key] = state


def guard_booking_approval_request(
    payload: TripBookingApprovalRequest,
    *,
    flights: list[FlightOption],
    stays: list[StayOption],
    transport_options: list[TransportOption],
) -> tuple[TripBookingApprovalRequest, list[str], list[GuardrailEvent]]:
    """Validate Layer 4 action guardrails before recording approval or unlocking booking handoff."""
    sanitized_trip_req, pii_all, events = guard_trip_plan_request(payload.trip_request)

    clean_notes = payload.approval_notes
    if clean_notes:
        notes_res = guard_text_input(clean_notes, field_name="approval_notes", check_scope=False)
        clean_notes = notes_res.sanitized_text
        pii_all.extend(notes_res.pii_redacted)
        events.extend(notes_res.events)

    existing_booking = payload.current_itinerary.booking_state
    if existing_booking is not None:
        flight_ids = {f.id for f in flights}
        stay_ids = {s.id for s in stays}
        transport_ids = {t.id for t in transport_options}

        if existing_booking.selected_flight_id and flight_ids and existing_booking.selected_flight_id not in flight_ids:
            raise GuardrailViolationError(
                "Selected flight option is no longer present in the current itinerary. Please re-select before approving.",
                layer="action",
                code="invalid_selected_flight_id",
                status_code=400,
            )
        if existing_booking.selected_stay_id and stay_ids and existing_booking.selected_stay_id not in stay_ids:
            raise GuardrailViolationError(
                "Selected accommodation option is no longer present in the current itinerary. Please re-select before approving.",
                layer="action",
                code="invalid_selected_stay_id",
                status_code=400,
            )
        if (
            existing_booking.selected_transport_id
            and transport_ids
            and existing_booking.selected_transport_id not in transport_ids
        ):
            raise GuardrailViolationError(
                "Selected transport option is no longer present in the current itinerary. Please re-select before approving.",
                layer="action",
                code="invalid_selected_transport_id",
                status_code=400,
            )

    sanitized_payload = payload.model_copy(
        update={
            "trip_request": sanitized_trip_req,
            "approval_notes": clean_notes,
        }
    )
    return sanitized_payload, list(dict.fromkeys(pii_all)), events
