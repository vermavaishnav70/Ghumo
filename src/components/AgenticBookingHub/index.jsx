import { useEffect, useState } from "react";
import {
  AlertIcon,
  CheckIcon,
  ExternalLinkIcon,
  FlightJetIcon,
  HotelIcon,
  LockIcon,
  PinIcon,
  PlaneIcon,
  StarIcon,
} from "../Common/Icons.jsx";
import {
  convertCostFieldAmount,
  convertUsdAmount,
  formatCurrencyAmount,
} from "../../utils/currency.js";
import "./style.css";

const WORKSPACE_TABS = [
  { id: "timeline", label: "Timeline" },
  { id: "bookings", label: "Bookings" },
  { id: "review", label: "Review & Book" },
];

const BOOKING_FILTERS = [
  { id: "all", label: "All Options" },
  { id: "flights", label: "Flights" },
  { id: "stays", label: "Stays & Hotels" },
];

const AgenticBookingHub = ({
  data,
  activeTab,
  onTabChange,
  onSelectOptions,
  onApproveBooking,
  onSubmitFeedback,
  updatingOptions = false,
  approvingBooking = false,
  displayCurrency: controlledCurrency = null,
  onDisplayCurrencyChange = null,
  children,
}) => {
  const [bookingFilter, setBookingFilter] = useState("all");
  const [confirmChecked, setConfirmChecked] = useState(false);
  const [approvalNotes, setApprovalNotes] = useState("");
  const [feedbackRating, setFeedbackRating] = useState(null);
  const [feedbackTags, setFeedbackTags] = useState([]);
  const [feedbackSubmitted, setFeedbackSubmitted] = useState(false);
  const [submittingFeedback, setSubmittingFeedback] = useState(false);

  const flights = data?.flights || [];
  const transportOptions = data?.transport_options || [];
  const stays = data?.stays || [];
  const costBreakdown = data?.cost_breakdown;
  const validationReport = data?.validation_report;
  const bookingState = data?.booking_state;
  const checkpoints = data?.checkpoints || [];
  const guardrailReport = data?.guardrail_report;
  const guardrailAlerts = (guardrailReport?.events || []).filter(
    (evt) => evt.severity === "warning" || evt.severity === "blocked"
  );
  const hasGuardrailBanner =
    Boolean(guardrailReport?.pii_redacted?.length) ||
    Boolean(guardrailReport?.downgraded_claims) ||
    Boolean(guardrailReport?.blocked_urls) ||
    guardrailAlerts.length > 0;

  const selectedFlightId =
    bookingState?.selected_flight_id ||
    flights.find((f) => f.recommended)?.id ||
    flights[0]?.id;
  const selectedTransportId =
    bookingState?.selected_transport_id ||
    transportOptions.find((t) => t.recommended)?.id ||
    transportOptions[0]?.id;
  const selectedStayId =
    bookingState?.selected_stay_id ||
    stays.find((s) => s.recommended)?.id ||
    stays[0]?.id;

  const isApproved = Boolean(bookingState?.approved_by_user);
  const isTestOrderConfirmed = Boolean(
    bookingState?.status === "test_order_confirmed" && bookingState?.booking_reference
  );

  const localCurrency = (costBreakdown?.currency || "USD").toUpperCase();
  const fxRate = Number(costBreakdown?.fx_rate_from_usd || 1);
  const canToggleCurrency = localCurrency !== "USD" && fxRate > 0;
  const [internalCurrency, setInternalCurrency] = useState(localCurrency);

  useEffect(() => {
    setInternalCurrency(localCurrency);
  }, [localCurrency]);

  const activeCurrency = canToggleCurrency
    ? controlledCurrency || internalCurrency
    : "USD";

  const handleSetCurrency = (nextCode) => {
    setInternalCurrency(nextCode);
    if (onDisplayCurrencyChange) {
      onDisplayCurrencyChange(nextCode);
    }
  };

  const formatCostField = (localVal) => {
    const converted = convertCostFieldAmount(localVal, {
      displayCurrency: activeCurrency,
      localCurrency,
      fxRate,
    });
    return formatCurrencyAmount(converted, activeCurrency);
  };

  const formatUsdOption = (usdVal) => {
    const converted = convertUsdAmount(usdVal, {
      displayCurrency: activeCurrency,
      localCurrency,
      fxRate,
    });
    return formatCurrencyAmount(converted, activeCurrency);
  };

  const formatTrustBadge = (option, verifiedLabel, estimatedLabel) => {
    const level = option?.trust_level || (option?.verified ? "VERIFIED" : "ESTIMATED");
    if (option?.verified || level === "VERIFIED") {
      return {
        cls: "verified",
        icon: "check",
        text: option?.is_test_mode ? "Duffel Sandbox Verified" : verifiedLabel,
      };
    }
    if (level === "HANDOFF") {
      return {
        cls: "handoff",
        icon: "link",
        text: "Provider Handoff",
      };
    }
    return {
      cls: "estimated",
      icon: "alert",
      text: estimatedLabel,
    };
  };

  const handleToggleFeedbackTag = (tag) => {
    setFeedbackTags((prev) =>
      prev.includes(tag) ? prev.filter((item) => item !== tag) : [...prev, tag]
    );
  };

  const handleSendFeedback = async (rating) => {
    if (!onSubmitFeedback || submittingFeedback) return;
    setFeedbackRating(rating);
    setSubmittingFeedback(true);
    try {
      await onSubmitFeedback({ rating, reason_tags: feedbackTags });
      setFeedbackSubmitted(true);
    } finally {
      setSubmittingFeedback(false);
    }
  };

  const handleStepClick = (stepName) => {
    if (stepName === "planning") onTabChange("timeline");
    if (stepName === "research" || stepName === "evaluation") onTabChange("bookings");
    if (stepName === "validation" || stepName === "review" || stepName === "booking") {
      onTabChange("review");
    }
  };

  const availableFilters =
    transportOptions.length > 0 && flights.length === 0
      ? [
          { id: "all", label: "All Options" },
          { id: "transport", label: "Trains & Ground" },
          { id: "stays", label: "Stays & Hotels" },
        ]
      : transportOptions.length > 0
        ? [
            { id: "all", label: "All Options" },
            { id: "flights", label: "Flights" },
            { id: "transport", label: "Trains & Ground" },
            { id: "stays", label: "Stays & Hotels" },
          ]
        : BOOKING_FILTERS;

  const showFlights =
    flights.length > 0 && (bookingFilter === "all" || bookingFilter === "flights");
  const showTransport =
    transportOptions.length > 0 &&
    (bookingFilter === "all" || bookingFilter === "transport");
  const showStays = bookingFilter === "all" || bookingFilter === "stays";

  return (
    <div className="agentic-hub">
      {/* Unified Dispatch Progress & Cost Summary Folio */}
      <div className="dispatch-folio-bar">
        {data?.agent_summary ? (
          <p className="dispatch-summary-copy">{data.agent_summary}</p>
        ) : null}

        {checkpoints.length > 0 ? (
          <div className="dispatch-checkpoint-rail" role="list" aria-label="Trip planning progress">
            {checkpoints.map((cp, idx) => (
              <button
                key={cp.step}
                type="button"
                role="listitem"
                className={`dispatch-checkpoint-step status-${cp.status}`}
                onClick={() => handleStepClick(cp.step)}
                title={cp.summary}
              >
                <span className={`dispatch-step-marker status-${cp.status}`}>
                  {cp.status === "completed" ? (
                    <CheckIcon size={11} />
                  ) : cp.status === "warning" ? (
                    <AlertIcon size={11} />
                  ) : (
                    <span className="tabular">{idx + 1}</span>
                  )}
                </span>
                <span className="dispatch-step-label">{cp.label.replace(/^\d+\.\s*/, "")}</span>
              </button>
            ))}
          </div>
        ) : null}

        {costBreakdown ? (
          <div className="dispatch-ledger-strip">
            <div className="dispatch-ledger-cell">
              <span className="dispatch-cell-key">Estimated Total</span>
              <span className="dispatch-cell-val tabular">
                {formatCostField(costBreakdown.estimated_total)}
                <small>
                  {" "}
                  ({formatCostField(costBreakdown.per_person_total)}/pax)
                </small>
              </span>
            </div>
            <div className="dispatch-ledger-cell">
              <span className="dispatch-cell-key">Budget Target</span>
              <span
                className={`dispatch-inline-tag ${
                  costBreakdown.within_budget ? "pine" : "terracotta"
                } tabular`}
              >
                {formatCostField(costBreakdown.budget_target)} ·{" "}
                {costBreakdown.within_budget ? "Within Budget" : "Over Target"}
              </span>
            </div>
            <div className="dispatch-ledger-cell">
              <span className="dispatch-cell-key">Price Validation</span>
              <span
                className={`dispatch-inline-tag ${
                  validationReport?.unverified_count === 0 ? "pine" : "saffron"
                } tabular`}
              >
                {validationReport?.verified_count ?? 0} Verified ·{" "}
                {validationReport?.unverified_count ?? 0} Estimated
              </span>
            </div>
            <div className="dispatch-ledger-cell">
              <span className="dispatch-cell-key">Booking Status</span>
              <span
                className={`dispatch-inline-tag ${
                  isApproved ? "pine" : "saffron"
                }`}
              >
                {isTestOrderConfirmed
                  ? `Test Order ${bookingState.booking_reference}`
                  : isApproved
                    ? "Approved for Handoff"
                    : "Awaiting Approval"}
              </span>
            </div>
          </div>
        ) : null}

        {hasGuardrailBanner ? (
          <div className="dispatch-guardrail-banner" role="status">
            <LockIcon size={14} />
            <div className="dispatch-guardrail-copy">
              <strong>Guardrails Active:</strong>{" "}
              {guardrailReport?.pii_redacted?.length
                ? `Redacted personal data (${guardrailReport.pii_redacted.join(", ")}) before LLM calls. `
                : ""}
              {guardrailReport?.downgraded_claims
                ? `Downgraded ${guardrailReport.downgraded_claims} unverified price claim(s) to estimates. `
                : ""}
              {guardrailReport?.blocked_urls
                ? `Blocked ${guardrailReport.blocked_urls} ungrounded URL(s). `
                : ""}
              {!guardrailReport?.pii_redacted?.length &&
              !guardrailReport?.downgraded_claims &&
              !guardrailReport?.blocked_urls &&
              guardrailAlerts[0]?.message
                ? guardrailAlerts[0].message
                : "Outputs verified against fetched sources & tool budgets."}
            </div>
          </div>
        ) : null}
      </div>

      {/* 3 Streamlined Workspace Tabs + Currency Toggle */}
      <div className="agentic-tabs-row">
        <div className="agentic-tabs-bar" role="tablist" aria-label="Trip workspace views">
          {WORKSPACE_TABS.map((tab) => {
            const bookingsCount =
              tab.id === "bookings"
                ? flights.length + transportOptions.length + stays.length
                : 0;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={activeTab === tab.id}
                className={`agentic-tab-btn ${activeTab === tab.id ? "active" : ""}`}
                onClick={() => onTabChange(tab.id)}
              >
                <span>{tab.label}</span>
                {bookingsCount > 0 ? (
                  <span className="agentic-tab-count tabular">{bookingsCount}</span>
                ) : null}
                {tab.id === "review" ? (
                  <span
                    className={`agentic-tab-dot ${isApproved ? "pine" : "saffron"}`}
                    aria-hidden="true"
                  />
                ) : null}
              </button>
            );
          })}
        </div>

        {canToggleCurrency ? (
          <div
            className="agentic-currency-toggle"
            role="group"
            aria-label="Display currency"
            title={`FX rate: 1 USD = ${fxRate.toFixed(2)} ${localCurrency}`}
          >
            <button
              type="button"
              className={`agentic-currency-btn ${
                activeCurrency === localCurrency ? "active" : ""
              }`}
              onClick={() => handleSetCurrency(localCurrency)}
            >
              {localCurrency}
            </button>
            <button
              type="button"
              className={`agentic-currency-btn ${
                activeCurrency === "USD" ? "active" : ""
              }`}
              onClick={() => handleSetCurrency("USD")}
            >
              USD ($)
            </button>
          </div>
        ) : null}
      </div>

      {/* Tab 1: Timeline */}
      {activeTab === "timeline" ? (
        <div className="agentic-tab-panel" key="tab-timeline">{children}</div>
      ) : null}

      {/* Tab 2: Unified Bookings (Flights + Stays) */}
      {activeTab === "bookings" ? (
        <div className="agentic-tab-panel" key="tab-bookings">
          <div className="bookings-filter-row">
            {availableFilters.map((filter) => (
              <button
                key={filter.id}
                type="button"
                className={`bookings-filter-pill ${
                  bookingFilter === filter.id ? "active" : ""
                }`}
                onClick={() => setBookingFilter(filter.id)}
              >
                {filter.label}
              </button>
            ))}
          </div>

          {showFlights ? (
            <section className="agentic-section-block">
              <div className="agentic-section-head">
                <div className="agentic-section-title-row">
                  <PlaneIcon size={18} />
                  <h2 className="agentic-section-title">Flights</h2>
                </div>
                <p className="agentic-section-sub">
                  Ranked by total fare, travel time, baggage rules, cancellation terms, and schedule fit.
                </p>
              </div>

              <div className="agentic-options-list">
                {flights.map((flight) => {
                  const isSelected = flight.id === selectedFlightId;
                  const flightBadge = formatTrustBadge(
                    flight,
                    "Live Verified",
                    "Fare Estimate"
                  );
                  return (
                    <div
                      key={flight.id}
                      className={`agentic-option-card ${isSelected ? "selected" : ""}`}
                    >
                      <div className="agentic-option-top">
                        <div className="agentic-option-badges">
                          <span className="agentic-fit-pill tabular">
                            {flight.fit_score}% Fit
                          </span>
                          <span className={`agentic-verify-pill ${flightBadge.cls}`}>
                            {flightBadge.icon === "check" ? (
                              <CheckIcon size={12} />
                            ) : flightBadge.icon === "link" ? (
                              <ExternalLinkIcon size={12} />
                            ) : (
                              <AlertIcon size={12} />
                            )}
                            <span>{flightBadge.text}</span>
                          </span>
                          {flight.is_test_mode ? (
                            <span className="agentic-sandbox-pill">Test Mode Fare</span>
                          ) : null}
                          {isSelected ? (
                            <span className="agentic-selected-pill">Selected</span>
                          ) : null}
                        </div>

                        <div className="agentic-option-price-box">
                          <div className="agentic-option-total tabular">
                            {formatUsdOption(flight.total_price)}
                          </div>
                          <div className="agentic-option-unit tabular">
                            {formatUsdOption(flight.price_per_person)} / person
                          </div>
                        </div>
                      </div>

                      <div className="agentic-option-title">
                        {flight.airline}{" "}
                        <span className="agentic-option-code tabular">
                          · {flight.flight_number} ({flight.cabin_class})
                        </span>
                      </div>

                      <div className="agentic-route-strip">
                        <div>
                          <div className="agentic-route-city">{flight.origin}</div>
                          <div className="agentic-route-time tabular">
                            {flight.departure_time}
                          </div>
                        </div>
                        <div className="agentic-route-mid">
                          <span className="agentic-route-duration tabular">
                            {flight.duration}
                          </span>
                          <div className="agentic-route-track-wrap">
                            <div className="agentic-route-line" />
                            <span
                              className={`agentic-route-jet ${
                                isSelected ? "cruising" : ""
                              }`}
                              aria-hidden="true"
                            >
                              <FlightJetIcon size={14} />
                            </span>
                          </div>
                          <span className="agentic-route-stops">
                            {flight.stops === 0
                              ? "Nonstop"
                              : `${flight.stops} Stop(s)`}
                          </span>
                        </div>
                        <div className="agentic-route-dest">
                          <div className="agentic-route-city">{flight.destination}</div>
                          <div className="agentic-route-time tabular">
                            {flight.arrival_time}
                          </div>
                        </div>
                      </div>

                      <p className="agentic-option-reason">{flight.fit_reason}</p>

                      <div className="agentic-option-meta-list">
                        <div>
                          <strong>Baggage:</strong> {flight.baggage_policy}
                        </div>
                        <div>
                          <strong>Cancellation:</strong> {flight.cancellation_terms}
                        </div>
                        <div className="agentic-rating-line">
                          <strong>Source:</strong> {flight.source_name} ·{" "}
                          <span className="agentic-inline-rating tabular">
                            {flight.rating} <StarIcon size={12} />
                          </span>
                        </div>
                      </div>

                      <div className="agentic-option-actions">
                        <button
                          type="button"
                          className={`agentic-select-btn ${
                            isSelected ? "active" : ""
                          }`}
                          disabled={updatingOptions || isSelected}
                          onClick={() =>
                            onSelectOptions({ selected_flight_id: flight.id })
                          }
                        >
                          {isSelected ? (
                            <>
                              <CheckIcon size={14} />
                              <span>Included in Plan</span>
                            </>
                          ) : updatingOptions ? (
                            "Updating..."
                          ) : (
                            "Select This Flight"
                          )}
                        </button>
                        <a
                          href={flight.booking_url}
                          target="_blank"
                          rel="noreferrer"
                          className="agentic-ext-link"
                        >
                          <span>Inspect on Provider</span>
                          <ExternalLinkIcon size={13} />
                        </a>
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>
          ) : null}

          {showTransport ? (
            <section className="agentic-section-block">
              <div className="agentic-section-head">
                <div className="agentic-section-title-row">
                  <PinIcon size={18} />
                  <h2 className="agentic-section-title">Trains &amp; Ground Transport</h2>
                </div>
                <p className="agentic-section-sub">
                  Flights were skipped based on your preference. Compare live schedules and fares on partner sites.
                </p>
              </div>

              <div className="agentic-options-list">
                {transportOptions.map((option) => {
                  const isSelected = option.id === selectedTransportId;
                  return (
                    <div
                      key={option.id}
                      className={`agentic-option-card ${isSelected ? "selected" : ""}`}
                    >
                      <div className="agentic-option-top">
                        <div className="agentic-option-badges">
                          <span className="agentic-fit-pill tabular">
                            {option.fit_score}% Fit
                          </span>
                          <span className="agentic-verify-pill handoff">
                            <ExternalLinkIcon size={12} />
                            <span>Partner Handoff</span>
                          </span>
                          {isSelected ? (
                            <span className="agentic-selected-pill">Selected</span>
                          ) : null}
                        </div>

                        <div className="agentic-option-price-box">
                          <div className="agentic-option-total">
                            {option.estimated_cost > 0
                              ? formatUsdOption(option.estimated_cost)
                              : "Live Fare"}
                          </div>
                          <div className="agentic-option-unit">{option.duration}</div>
                        </div>
                      </div>

                      <div className="agentic-option-main">
                        <h3 className="agentic-option-title">
                          {option.mode} · {option.provider}
                        </h3>
                        <p className="agentic-option-sub">{option.route_summary}</p>
                        {option.fit_reason ? (
                          <p className="agentic-option-reason">{option.fit_reason}</p>
                        ) : null}
                      </div>

                      <div className="agentic-option-meta-list">
                        <div>
                          <strong>Cancellation:</strong> {option.cancellation_terms}
                        </div>
                        <div>
                          <strong>Source:</strong> {option.source_name}
                        </div>
                      </div>

                      <div className="agentic-option-actions">
                        <button
                          type="button"
                          className={`agentic-select-btn ${
                            isSelected ? "active" : ""
                          }`}
                          disabled={updatingOptions || isSelected}
                          onClick={() =>
                            onSelectOptions({ selected_transport_id: option.id })
                          }
                        >
                          {isSelected ? (
                            <>
                              <CheckIcon size={14} />
                              <span>Included in Plan</span>
                            </>
                          ) : updatingOptions ? (
                            "Updating..."
                          ) : (
                            "Select This Option"
                          )}
                        </button>
                        <a
                          href={option.booking_url}
                          target="_blank"
                          rel="noreferrer"
                          className="agentic-ext-link"
                        >
                          <span>Check Live Schedules</span>
                          <ExternalLinkIcon size={13} />
                        </a>
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>
          ) : null}

          {showStays ? (
            <section className="agentic-section-block">
              <div className="agentic-section-head">
                <div className="agentic-section-title-row">
                  <HotelIcon size={18} />
                  <h2 className="agentic-section-title">Stays & Hotels</h2>
                </div>
                <p className="agentic-section-sub">
                  Evaluated for neighborhood access to your daily itinerary, guest ratings, nightly rates, and cancellation rules.
                </p>
              </div>

              <div className="agentic-options-list">
                {stays.map((stay) => {
                  const isSelected = stay.id === selectedStayId;
                  const stayBadge = formatTrustBadge(
                    stay,
                    "Rate Verified",
                    "Seasonal Estimate"
                  );
                  return (
                    <div
                      key={stay.id}
                      className={`agentic-option-card ${isSelected ? "selected" : ""}`}
                    >
                      <div className="agentic-option-top">
                        <div className="agentic-option-badges">
                          <span className="agentic-fit-pill tabular">
                            {stay.fit_score}% Fit
                          </span>
                          <span className={`agentic-verify-pill ${stayBadge.cls}`}>
                            {stayBadge.icon === "check" ? (
                              <CheckIcon size={12} />
                            ) : stayBadge.icon === "link" ? (
                              <ExternalLinkIcon size={12} />
                            ) : (
                              <AlertIcon size={12} />
                            )}
                            <span>{stayBadge.text}</span>
                          </span>
                          {isSelected ? (
                            <span className="agentic-selected-pill">Selected</span>
                          ) : null}
                        </div>

                        <div className="agentic-option-price-box">
                          <div className="agentic-option-total tabular">
                            {formatUsdOption(stay.total_price)}
                          </div>
                          <div className="agentic-option-unit tabular">
                            {formatUsdOption(stay.price_per_night)}/night ·{" "}
                            {stay.nights} nights
                          </div>
                        </div>
                      </div>

                      <div className="agentic-option-title">
                        {stay.name}{" "}
                        <span className="agentic-option-code tabular">
                          · {stay.rating} <StarIcon size={12} /> · {stay.property_type}
                        </span>
                      </div>

                      <div className="agentic-stay-neighborhood">
                        <PinIcon size={13} />
                        <span>{stay.neighborhood}</span>
                      </div>

                      <p className="agentic-option-reason">{stay.fit_reason}</p>

                      <div className="agentic-amenity-chips">
                        {(stay.amenities || []).map((amenity) => (
                          <span className="agentic-amenity-chip" key={amenity}>
                            {amenity}
                          </span>
                        ))}
                      </div>

                      <div className="agentic-option-meta-list">
                        <div>
                          <strong>Cancellation Terms:</strong>{" "}
                          {stay.cancellation_terms}
                        </div>
                        <div>
                          <strong>Source:</strong> {stay.source_name}
                        </div>
                      </div>

                      <div className="agentic-option-actions">
                        <button
                          type="button"
                          className={`agentic-select-btn ${
                            isSelected ? "active" : ""
                          }`}
                          disabled={updatingOptions || isSelected}
                          onClick={() =>
                            onSelectOptions({ selected_stay_id: stay.id })
                          }
                        >
                          {isSelected ? (
                            <>
                              <CheckIcon size={14} />
                              <span>Included in Plan</span>
                            </>
                          ) : updatingOptions ? (
                            "Updating..."
                          ) : (
                            "Select This Stay"
                          )}
                        </button>
                        <a
                          href={stay.booking_url}
                          target="_blank"
                          rel="noreferrer"
                          className="agentic-ext-link"
                        >
                          <span>Inspect Property</span>
                          <ExternalLinkIcon size={13} />
                        </a>
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>
          ) : null}
        </div>
      ) : null}

      {/* Tab 3: Review, Validation & Explicit Booking Approval */}
      {activeTab === "review" ? (
        <div className="agentic-tab-panel" key="tab-review">
          <section className="agentic-section-block">
            <div className="agentic-section-head">
              <div className="agentic-section-title-row">
                <LockIcon size={18} />
                <h2 className="agentic-section-title">
                  Final Cost Ledger, Validation & Booking Approval
                </h2>
              </div>
              <p className="agentic-section-sub">
                Inspect verified vs. estimated fares, exclusions, and cancellation terms before unlocking provider booking links.
              </p>
            </div>

            {costBreakdown ? (
              <div className="agentic-cost-table">
                <div className="agentic-cost-row">
                  <span>Selected Flight ({costBreakdown.travelers} traveler(s))</span>
                  <strong className="tabular">
                    {formatCostField(costBreakdown.flights_total)}
                  </strong>
                </div>
                <div className="agentic-cost-row">
                  <span>Selected Accommodation</span>
                  <strong className="tabular">
                    {formatCostField(costBreakdown.stays_total)}
                  </strong>
                </div>
                <div className="agentic-cost-row">
                  <span>Itinerary Activities ({costBreakdown.travelers} traveler(s))</span>
                  <strong className="tabular">
                    {formatCostField(costBreakdown.activities_total)}
                  </strong>
                </div>
                <div className="agentic-cost-row total">
                  <div>
                    <div>Total Estimated Trip Cost ({activeCurrency})</div>
                    <small className="tabular">
                      {formatCostField(costBreakdown.per_person_total)} per traveler ·
                      Target budget: {formatCostField(costBreakdown.budget_target)}
                    </small>
                  </div>
                  <div className="agentic-cost-grand tabular">
                    {formatCostField(costBreakdown.estimated_total)}
                  </div>
                </div>
              </div>
            ) : null}

            {/* Validation Flags & Itemized Verification */}
            {validationReport?.flags?.length ? (
              <div className="agentic-flags-box">
                <div className="agentic-flags-title">
                  <AlertIcon size={15} />
                  <span>Items Requiring Live Confirmation Before Payment</span>
                </div>
                <ul className="agentic-flags-list">
                  {validationReport.flags.map((flag, idx) => (
                    <li key={idx}>{flag}</li>
                  ))}
                </ul>
              </div>
            ) : null}

            <div className="agentic-validation-items">
              {(validationReport?.items || []).map((item, idx) => (
                <div className="agentic-validation-row" key={idx}>
                  <div className="agentic-validation-row-top">
                    <div className="agentic-validation-name-group">
                      <span className="agentic-validation-cat">{item.category}</span>
                      <span className="agentic-validation-name">
                        {item.item_name}
                      </span>
                    </div>
                    <span
                      className={`agentic-verify-pill ${
                        item.verified ? "verified" : "estimated"
                      }`}
                    >
                      {item.status_label}
                    </span>
                  </div>
                  <p className="agentic-validation-detail">{item.detail}</p>
                  <div className="agentic-validation-source">
                    Source: {item.source}
                  </div>
                </div>
              ))}
            </div>

            <div className="agentic-two-col-cards">
              <div className="agentic-info-box">
                <h3>Exclusions (Not Included in Estimate)</h3>
                <ul>
                  {(validationReport?.exclusions || []).map((exc, i) => (
                    <li key={i}>{exc}</li>
                  ))}
                </ul>
              </div>
              <div className="agentic-info-box">
                <h3>Data Sources & Cancellation Terms</h3>
                <p>{validationReport?.cancellation_summary}</p>
                <div className="agentic-source-tags">
                  {(validationReport?.live_sources_used || []).map((src) => (
                    <span key={src} className="agentic-amenity-chip">
                      {src}
                    </span>
                  ))}
                </div>
              </div>
            </div>

            <div className="agentic-limitation-banner">
              <strong>Provider & Payment Disclosure:</strong>{" "}
              {bookingState?.limitation_notice}
            </div>

            {!isApproved ? (
              <div className="agentic-approval-gate">
                <h3 className="agentic-approval-title">
                  Traveler Approval Checkpoint
                </h3>
                <label className="agentic-checkbox-row">
                  <input
                    type="checkbox"
                    checked={confirmChecked}
                    onChange={(e) => setConfirmChecked(e.target.checked)}
                  />
                  <span>
                    I have reviewed the selected flight, stay, local transit, price
                    estimates, exclusions, and cancellation policies, and I authorize
                    preparing the guided booking links.
                  </span>
                </label>

                <input
                  type="text"
                  className="agentic-notes-input"
                  placeholder="Optional booking notes (e.g., aisle seat preference, late check-in)..."
                  value={approvalNotes}
                  onChange={(e) => setApprovalNotes(e.target.value)}
                />

                <button
                  type="button"
                  className="agentic-approve-btn"
                  disabled={!confirmChecked || approvingBooking}
                  onClick={() =>
                    onApproveBooking({
                      approved: true,
                      approval_notes: approvalNotes,
                      idempotency_key: `idem-${selectedFlightId || "f"}-${selectedStayId || "s"}`,
                      thread_id: bookingState?.thread_id || null,
                    })
                  }
                >
                  <CheckIcon size={16} />
                  <span>
                    {approvingBooking
                      ? "Recording Approval..."
                      : "Approve Trip Plan & Unlock Booking Links"}
                  </span>
                </button>
              </div>
            ) : (
              <div className="agentic-approved-panel">
                <div className="agentic-approved-header">
                  <div>
                    <span className="agentic-verify-pill verified">
                      <CheckIcon size={12} />
                      <span>
                        {isTestOrderConfirmed
                          ? `Duffel Test Order Confirmed (${bookingState.booking_reference})`
                          : "Explicitly Approved"}
                      </span>
                    </span>
                    <h3 className="agentic-approval-title" style={{ marginTop: "8px" }}>
                      {isTestOrderConfirmed
                        ? `Sandbox Flight Order ${bookingState.provider_order_id} & Stay Handoffs`
                        : "Guided Booking Checklist & Provider Handoff"}
                    </h3>
                  </div>
                  <button
                    type="button"
                    className="agentic-revoke-btn"
                    disabled={approvingBooking}
                    onClick={() =>
                      onApproveBooking({ approved: false, approval_notes: null })
                    }
                  >
                    Revoke Approval
                  </button>
                </div>

                {isTestOrderConfirmed ? (
                  <div className="agentic-test-order-banner">
                    <strong>Simulated Sandbox Booking Reference:</strong>{" "}
                    <code className="tabular">{bookingState.booking_reference}</code> ·{" "}
                    No real card was charged or live airline ticket issued.
                  </div>
                ) : null}

                <div className="agentic-booking-links-grid">
                  {(bookingState?.booking_links || []).map((link, idx) => (
                    <div className="agentic-booking-link-card" key={idx}>
                      <div className="agentic-booking-link-top">
                        <span className="agentic-validation-cat">
                          {link.category}
                        </span>
                        <strong className="agentic-booking-link-amt tabular">
                          {(link.currency || "USD").toUpperCase() === "USD"
                            ? formatUsdOption(link.amount)
                            : formatCurrencyAmount(link.amount, link.currency)}
                        </strong>
                      </div>
                      <div className="agentic-booking-link-title">
                        {link.title}
                      </div>
                      <div className="agentic-booking-link-meta">
                        Provider: {link.provider} · {link.cancellation_note}
                      </div>
                      <a
                        href={link.url}
                        target="_blank"
                        rel="noreferrer"
                        className="agentic-checkout-link"
                      >
                        <span>Continue to {link.provider}</span>
                        <ExternalLinkIcon size={13} />
                      </a>
                    </div>
                  ))}
                </div>

                <div className="agentic-steps-box">
                  <h4>Recommended Booking Sequence</h4>
                  <ul className="agentic-steps-list">
                    {(bookingState?.booking_steps || []).map((step, i) => (
                      <li key={i}>{step}</li>
                    ))}
                  </ul>
                </div>
              </div>
            )}

            {onSubmitFeedback ? (
              <div className="agentic-feedback-strip">
                <div className="agentic-feedback-head">
                  <strong>Rate this agent plan & validation</strong>
                  {feedbackSubmitted ? (
                    <span className="agentic-verify-pill verified">
                      <CheckIcon size={12} />
                      <span>Feedback recorded</span>
                    </span>
                  ) : null}
                </div>
                <div className="agentic-feedback-tags">
                  {[
                    "Great fit",
                    "Too expensive",
                    "Bad flight times",
                    "Stale price",
                  ].map((tag) => (
                    <button
                      key={tag}
                      type="button"
                      className={`bookings-filter-pill ${
                        feedbackTags.includes(tag) ? "active" : ""
                      }`}
                      disabled={feedbackSubmitted}
                      onClick={() => handleToggleFeedbackTag(tag)}
                    >
                      {tag}
                    </button>
                  ))}
                </div>
                <div className="agentic-feedback-actions">
                  <button
                    type="button"
                    className={`agentic-select-btn ${
                      feedbackRating === "up" ? "active" : ""
                    }`}
                    disabled={feedbackSubmitted || submittingFeedback}
                    onClick={() => handleSendFeedback("up")}
                  >
                    Helpful Plan
                  </button>
                  <button
                    type="button"
                    className={`agentic-revoke-btn ${
                      feedbackRating === "down" ? "active" : ""
                    }`}
                    disabled={feedbackSubmitted || submittingFeedback}
                    onClick={() => handleSendFeedback("down")}
                  >
                    Needs Work
                  </button>
                </div>
              </div>
            ) : null}
          </section>
        </div>
      ) : null}
    </div>
  );
};

export default AgenticBookingHub;
