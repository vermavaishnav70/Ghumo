import { useState } from "react";
import { ArrowRightIcon } from "../Common/Icons.jsx";
import { convertUsdAmount, formatCurrencyAmount } from "../../utils/currency.js";

const CHAT_STARTERS = [
  {
    id: "kyoto-4",
    title: "Four days in Kyoto",
    subtitle: "Shrines, cedar trails & matcha from Mumbai",
    prompt:
      "Plan a 4-day trip from Mumbai to Kyoto in November for 2 travelers on a Medium budget",
    tint: "#F7E7E4",
    glyph: (
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M4 8h16M7 12h10M8 8v11M16 8v11" />
      </svg>
    ),
  },
  {
    id: "lisbon-wknd",
    title: "A long weekend in Lisbon",
    subtitle: "Tram rides, custard tarts & sunset viewpoints",
    prompt:
      "Plan a 3-day trip from London to Lisbon for 2 travelers on a Medium budget",
    tint: "#E8EFF6",
    glyph: (
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="6" y="7" width="12" height="10" rx="2" />
        <path d="M6 12h12M9 20h6" />
      </svg>
    ),
  },
  {
    id: "warm-dec",
    title: "Somewhere warm in December",
    subtitle: "Coastal calm, heritage walks & coastal seafood",
    prompt:
      "Plan a 4-day relaxation trip from New Delhi to Goa in December for 2 travelers",
    tint: "#F6EFE2",
    glyph: (
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <circle cx="12" cy="10" r="3.5" />
        <path d="M4 17c3-1.5 5.5-1.5 8 0s5 1.5 8 0" />
      </svg>
    ),
  },
  {
    id: "cheap-eu",
    title: "A cheap week in Europe",
    subtitle: "Walkable squares, transit passes & bakeries",
    prompt:
      "Plan a 5-day Low budget trip from London to Lisbon for 1 traveler focused on food and walking",
    tint: "#EAEFE7",
    glyph: (
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M4 19h16M6 15l4-5 3 3 5-6" />
      </svg>
    ),
  },
];

const UpArrowIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 19V5" />
    <path d="m6 11 6-6 6 6" />
  </svg>
);

const RESHAPE_CHIPS = [
  "Make Day 2 slower with café stops",
  "Swap to a quieter neighborhood stay",
  "Keep total inside budget",
];

const ChatView = ({
  ambientWeather,
  messages,
  sending,
  liveStep,
  chatError,
  activeTripData,
  activeTripRequest,
  isAuthenticated,
  onSendMessage,
  onAnswerClarification,
  onOpenItinerary,
}) => {
  const [input, setInput] = useState("");
  const [draftAnswers, setDraftAnswers] = useState({});

  const handleSubmit = async (event) => {
    event.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || sending) return;
    if (isAuthenticated) {
      setInput("");
    }
    const sent = await onSendMessage(trimmed);
    if (sent) {
      setInput("");
    }
  };

  const handleSelectOption = (msgIdx, field, option) => {
    setDraftAnswers((prev) => ({
      ...prev,
      [msgIdx]: {
        ...(prev[msgIdx] || {}),
        [field]: option,
      },
    }));
  };

  const handleConfirmSelections = async (msgIdx, questions) => {
    const selected = draftAnswers[msgIdx] || {};
    if (Object.keys(selected).length === 0 || sending) return;
    await onAnswerClarification(selected, questions);
  };

  const renderTrustLabel = (option, fallback) => {
    if (!option) return fallback;
    if (option.is_test_mode) return "Duffel Sandbox";
    if (option.trust_level === "VERIFIED" || option.verified) return "Verified";
    if (option.trust_level === "HANDOFF") return "Handoff";
    return "Estimated";
  };

  return (
    <div>
      {messages.length === 0 ? (
        <div className="planner-chat-hero">
          <p className="planner-ambient-line">
            <span className="planner-ambient-dot" aria-hidden="true" />
            <span>{ambientWeather?.line || "Checking the sky where you are…"}</span>
          </p>
          <h1 className="planner-display-title">Where shall we go?</h1>
          <div className="planner-starter-grid cols-4">
            {CHAT_STARTERS.map((starter) => (
              <button
                key={starter.id}
                type="button"
                className="planner-starter-card"
                disabled={sending}
                onClick={() => onSendMessage(starter.prompt)}
              >
                <span
                  className="planner-starter-icon"
                  style={{ background: starter.tint }}
                >
                  {starter.glyph}
                </span>
                <div>
                  <h3 className="planner-starter-title">{starter.title}</h3>
                  <p className="planner-starter-sub">{starter.subtitle}</p>
                </div>
              </button>
            ))}
          </div>
        </div>
      ) : (
        <div className="planner-chat-thread">
          {messages.map((msg, idx) => {
            if (msg.role === "user") {
              return (
                <div key={idx} className="planner-msg-user">
                  {msg.content}
                </div>
              );
            }

            const planSnapshot = msg.tripData;
            const topFlight = planSnapshot?.flights?.[0];
            const topStay = planSnapshot?.stays?.[0];
            const totalEst = planSnapshot?.cost_breakdown?.estimated_total;
            const currency = planSnapshot?.cost_breakdown?.currency || "USD";
            const fxRate = Number(
              planSnapshot?.cost_breakdown?.fx_rate_from_usd || 1
            );
            const selectableCount = (msg.questions || []).filter(
              (q) => q.options?.length > 0
            ).length;
            const selectedCount = Object.keys(draftAnswers[idx] || {}).length;
            const guardAlerts = (planSnapshot?.guardrail_report?.events || []).filter(
              (evt) => evt.severity === "warning" || evt.severity === "blocked"
            );

            return (
              <div key={idx} className="planner-msg-assistant">
                <p className="planner-assistant-prose">{msg.content}</p>

                {msg.questions?.length ? (
                  <div className="planner-clarify-box">
                    {msg.questions.map((q) => {
                      const chosen = (draftAnswers[idx] || {})[q.field];
                      const isLatestCard = idx === messages.length - 1;
                      return (
                        <div key={q.field} className="planner-clarify-question">
                          <label>{q.question}</label>
                          {q.options?.length ? (
                            <div className="planner-followups-row" style={{ marginTop: 0 }}>
                              {q.options.map((opt) => (
                                <button
                                  key={opt}
                                  type="button"
                                  className={`planner-followup-chip ${
                                    chosen === opt ? "selected" : ""
                                  }`}
                                  disabled={sending || !isLatestCard}
                                  onClick={() =>
                                    handleSelectOption(idx, q.field, opt)
                                  }
                                >
                                  {opt}
                                </button>
                              ))}
                            </div>
                          ) : null}
                        </div>
                      );
                    })}

                    {idx === messages.length - 1 && selectableCount > 0 ? (
                      <div className="planner-clarify-footer">
                        <span className="planner-clarify-count">
                          {selectedCount} of {selectableCount} selected
                        </span>
                        <button
                          type="button"
                          className="planner-primary-pill coral"
                          disabled={sending || selectedCount < selectableCount}
                          onClick={() =>
                            handleConfirmSelections(idx, msg.questions)
                          }
                        >
                          <span>Continue</span>
                          <ArrowRightIcon size={14} />
                        </button>
                      </div>
                    ) : null}
                  </div>
                ) : null}

                {planSnapshot ? (
                  <div className="planner-plan-preview-card">
                    <div className="planner-plan-preview-head">
                      <h3>
                        {activeTripRequest?.destination || "Trip"} ·{" "}
                        {planSnapshot.itinerary?.length || 0} Days
                      </h3>
                      {totalEst !== undefined ? (
                        <span className="planner-spread-pill tabular">
                          Est. {formatCurrencyAmount(totalEst, currency)}
                        </span>
                      ) : null}
                    </div>

                    {guardAlerts.length > 0 ? (
                      <div className="planner-guardrail-note" style={{ marginBottom: 0 }}>
                        {guardAlerts[0].message || guardAlerts[0].detail}
                      </div>
                    ) : null}

                    <div className="planner-plan-preview-stats">
                      <div className="planner-stat-box">
                        <span>Flight · {renderTrustLabel(topFlight, "Estimated")}</span>
                        <strong>
                          {topFlight
                            ? `${topFlight.airline} (${formatCurrencyAmount(
                                convertUsdAmount(topFlight.total_price, {
                                  displayCurrency: currency,
                                  localCurrency: currency,
                                  fxRate,
                                }),
                                currency
                              )})`
                            : "Compare in Bookings"}
                        </strong>
                      </div>
                      <div className="planner-stat-box">
                        <span>Stay · {renderTrustLabel(topStay, "Estimated")}</span>
                        <strong>
                          {topStay
                            ? `${topStay.name} (${formatCurrencyAmount(
                                convertUsdAmount(topStay.price_per_night, {
                                  displayCurrency: currency,
                                  localCurrency: currency,
                                  fxRate,
                                }),
                                currency
                              )}/nt)`
                            : "Compare in Bookings"}
                        </strong>
                      </div>
                      <div className="planner-stat-box">
                        <span>Approval Gate</span>
                        <strong>
                          {planSnapshot.booking_state?.status === "test_order_confirmed"
                            ? `Booked (${planSnapshot.booking_state.booking_reference})`
                            : "Awaiting your sign-off"}
                        </strong>
                      </div>
                    </div>

                    {planSnapshot.itinerary?.length ? (
                      <div style={{ fontSize: "13px", color: "#555555", lineHeight: 1.55 }}>
                        {planSnapshot.itinerary.slice(0, 3).map((day) => (
                          <div key={day.day}>
                            <strong style={{ color: "#111111" }}>{day.day}:</strong>{" "}
                            {(day.activities || [])
                              .slice(0, 3)
                              .map((a) => a.name)
                              .join(" → ")}
                          </div>
                        ))}
                      </div>
                    ) : null}

                    <div
                      style={{
                        display: "flex",
                        flexWrap: "wrap",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: "10px",
                      }}
                    >
                      <button
                        type="button"
                        className="planner-primary-pill"
                        onClick={onOpenItinerary}
                      >
                        <span>Open Full Itinerary &amp; Book</span>
                        <ArrowRightIcon size={15} />
                      </button>

                      <div className="planner-followups-row" style={{ marginTop: 0 }}>
                        {RESHAPE_CHIPS.map((chip) => (
                          <button
                            key={chip}
                            type="button"
                            className="planner-followup-chip"
                            disabled={sending}
                            onClick={() => onSendMessage(chip)}
                          >
                            {chip}
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>
                ) : null}
              </div>
            );
          })}

          {sending ? (
            <div className="planner-live-pill">
              <span className="planner-ambient-dot" aria-hidden="true" />
              <span>{liveStep || "Planning and checking options…"}</span>
            </div>
          ) : null}
        </div>
      )}

      {chatError ? (
        <div className="planner-inline-error" style={{ marginTop: "16px" }}>
          {chatError}
        </div>
      ) : null}

      <div className="planner-bottom-dock">
        <form className="planner-pill-composer" onSubmit={handleSubmit}>
          <input
            type="text"
            className="planner-pill-input"
            value={input}
            onChange={(event) => setInput(event.target.value)}
            placeholder={
              activeTripData
                ? "Ask to adjust a day, swap stays, or trim budget…"
                : "Ask your travel agent anything…"
            }
            aria-label="Message travel planner"
          />
          <button
            type="submit"
            className={`planner-coral-send ${input.trim() ? "ready" : ""}`}
            disabled={sending || !input.trim()}
            aria-label="Send message"
          >
            <UpArrowIcon />
          </button>
        </form>
      </div>
    </div>
  );
};

export default ChatView;
