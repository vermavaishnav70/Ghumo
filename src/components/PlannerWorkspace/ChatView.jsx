import { useState } from "react";
import { ArrowRightIcon } from "../Common/Icons.jsx";
import {
  BUDGET_CURRENCIES,
  convertUsdAmount,
  describeBudgetTierFromUsd,
  formatCurrencyAmount,
  getBudgetSliderConfig,
  sliderValueToUsd,
  usdToSliderValue,
} from "../../utils/currency.js";
import { ProcessingPill, SaveHeart } from "./ScrapbookPrimitives.jsx";

const CHAT_STARTERS = [
  {
    id: "kyoto-4",
    title: "Four days in Kyoto",
    subtitle: "Shrines, cedar trails & matcha from Mumbai",
    prompt:
      "Plan a 4-day trip from Mumbai to Kyoto in November for 2 travelers on a Medium budget",
    tint: "#FFF0F1",
    glyph: (
      <svg
        width="20"
        height="20"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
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
    tint: "#F2F6FA",
    glyph: (
      <svg
        width="20"
        height="20"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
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
    tint: "#FFF8E6",
    glyph: (
      <svg
        width="20"
        height="20"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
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
    tint: "#F0F6F0",
    glyph: (
      <svg
        width="20"
        height="20"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M4 19h16M6 15l4-5 3 3 5-6" />
      </svg>
    ),
  },
];

const UpArrowIcon = () => (
  <svg
    width="16"
    height="16"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2.2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <path d="M12 19V5" />
    <path d="m6 11 6-6 6 6" />
  </svg>
);

const RESHAPE_CHIPS = [
  "Make Day 2 slower with café stops",
  "Swap to a quieter neighborhood stay",
  "Keep total inside budget",
];

const isBudgetClarification = (q) => {
  const field = String(q?.field || "").toLowerCase();
  const text = String(q?.question || "").toLowerCase();
  return field.includes("budget") || text.includes("budget");
};

const mapSliderToOption = (usdAmount, localAmount, currencyCode, options = []) => {
  const { tier, label } = describeBudgetTierFromUsd(
    usdAmount,
    currencyCode,
    localAmount
  );
  const formatted = formatCurrencyAmount(localAmount, currencyCode);
  if (!Array.isArray(options) || options.length === 0) {
    return `${tier} (${formatted})`;
  }
  const lowerOpts = options.map((o) => String(o).toLowerCase());
  const exact = options.find((_, i) => {
    if (tier === "Low") return /low|budget|backpack|econ|cheap/.test(lowerOpts[i]);
    if (tier === "Medium") return /med|balanc|mid|moderat/.test(lowerOpts[i]);
    return /high|lux|comfort|prem/.test(lowerOpts[i]);
  });
  return exact ? `${exact} (${formatted})` : `${label} (${formatted})`;
};

const slugId = (prefix, label) =>
  `${prefix}-${String(label || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "")}`;

const ChatView = ({
  ambientWeather,
  messages,
  sending,
  liveStep,
  chatError,
  activeTripData,
  activeTripRequest,
  activeDestination = "",
  dates = "",
  budgetAmount = 2200,
  budgetCurrency = "USD",
  onBudgetChange,
  onBudgetCurrencyChange,
  boardItems = [],
  heartedIds = new Set(),
  isAuthenticated,
  onSendMessage,
  onAnswerClarification,
  onToggleHeart,
  onOpenItinerary,
  onOpenBookings,
  onOpenExplore,
}) => {
  const [input, setInput] = useState("");
  const [draftAnswers, setDraftAnswers] = useState({});
  const liveCurrency = activeTripData?.cost_breakdown?.currency || null;
  const liveFxRate = activeTripData?.cost_breakdown?.fx_rate_from_usd || null;
  const sliderCfg = getBudgetSliderConfig(budgetCurrency, {
    liveCurrency,
    liveFxRate,
  });
  const localBudgetValue = usdToSliderValue(budgetAmount, sliderCfg);
  const budgetMeta = describeBudgetTierFromUsd(
    budgetAmount,
    sliderCfg.currency,
    localBudgetValue
  );
  const currencyOptions = BUDGET_CURRENCIES.includes(sliderCfg.currency)
    ? BUDGET_CURRENCIES
    : [sliderCfg.currency, ...BUDGET_CURRENCIES];
  const scaleTicks = sliderCfg.ticks || [
    sliderCfg.min,
    usdToSliderValue(2500, sliderCfg),
    usdToSliderValue(5500, sliderCfg),
    sliderCfg.max,
  ];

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

  const handleConfirmSelections = async (msgIdx, questions = []) => {
    const selected = { ...(draftAnswers[msgIdx] || {}) };
    for (const q of questions) {
      if (isBudgetClarification(q) && !selected[q.field]) {
        selected[q.field] = mapSliderToOption(
          budgetAmount,
          localBudgetValue,
          sliderCfg.currency,
          q.options
        );
      }
    }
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

  const isSaved = (id, name) => {
    if (heartedIds.has(id)) return true;
    const norm = String(name || "").trim().toLowerCase();
    if (!norm) return false;
    return boardItems.some(
      (b) => String(b.name || b.title || "").trim().toLowerCase() === norm
    );
  };

  const scheduledCount = boardItems.filter((item) => Boolean(item.day)).length;
  const favCount = boardItems.filter(
    (item) => !item.day && item.kind !== "stay"
  ).length;
  const stayCount = boardItems.filter((item) => item.kind === "stay").length;

  return (
    <div className="planner-chat-scrapbook">
      {boardItems.length > 0 || activeDestination || dates ? (
        <div
          className="planner-chat-sync-strip"
          aria-label="Live Itinerary Board sync"
        >
          <div className="planner-chat-sync-left">
            <span className="planner-hand-tag">synced with your board</span>
            <div className="planner-chat-sync-meta">
              <strong>{activeDestination || "Active Trip"}</strong>
              {dates ? <span className="planner-spread-pill">{dates}</span> : null}
              <span className="planner-chat-sync-counts">
                {boardItems.length > 0
                  ? `${boardItems.length} pinned${
                      scheduledCount ? ` · ${scheduledCount} scheduled` : ""
                    }${favCount ? ` · ${favCount} favs` : ""}${
                      stayCount ? ` · ${stayCount} stays` : ""
                    }`
                  : "No places pinned yet"}
              </span>
            </div>
          </div>

          <div className="planner-chat-sync-actions">
            {onOpenExplore ? (
              <button
                type="button"
                className="planner-followup-chip"
                onClick={onOpenExplore}
              >
                Explore
              </button>
            ) : null}
            <button
              type="button"
              className="planner-primary-pill"
              onClick={onOpenItinerary}
            >
              <span>View on Itinerary Board</span>
              <ArrowRightIcon size={14} />
            </button>
          </div>
        </div>
      ) : null}

      <div className="planner-chat-budget-bar" aria-label="Trip budget slider">
        <div className="planner-budget-slider-head">
          <span className="planner-hand-tag">target budget</span>
          <div className="planner-budget-readout">
            <select
              className="planner-currency-select"
              value={sliderCfg.currency}
              aria-label="Budget currency"
              onChange={(event) =>
                onBudgetCurrencyChange?.(event.target.value)
              }
            >
              {currencyOptions.map((code) => (
                <option key={code} value={code}>
                  {code}
                </option>
              ))}
            </select>
            <strong className="planner-budget-amount tabular">
              {formatCurrencyAmount(localBudgetValue, sliderCfg.currency)}
            </strong>
            <span className="planner-budget-tier-badge">{budgetMeta.label}</span>
          </div>
        </div>
        <input
          type="range"
          className="planner-budget-range"
          min={sliderCfg.min}
          max={sliderCfg.max}
          step={sliderCfg.step}
          value={localBudgetValue}
          aria-label="Trip budget range"
          onChange={(event) => {
            const nextLocal = Number(event.target.value);
            onBudgetChange?.(sliderValueToUsd(nextLocal, sliderCfg));
          }}
        />
        <div className="planner-budget-scale">
          {scaleTicks.map((tick, tickIdx) => (
            <span key={tick}>
              {formatCurrencyAmount(tick, sliderCfg.currency)}
              {tickIdx === scaleTicks.length - 1 ? "+" : ""}
            </span>
          ))}
        </div>
      </div>

      {messages.length === 0 ? (
        <div className="planner-chat-hero">
          <p className="planner-ambient-line">
            <span className="planner-ambient-dot" aria-hidden="true" />
            <span>
              {ambientWeather?.line || "Checking the sky where you are…"}
            </span>
          </p>
          <h1 className="planner-display-title">Where shall we go?</h1>
          <p className="planner-chat-hand-sub">
            tell me the vibe, dates, or budget — everything stays synced with
            Explore &amp; your Itinerary Board
          </p>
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
                <div key={idx} className="planner-msg-user-wrap">
                  <span className="planner-msg-user-hand">note</span>
                  <div className="planner-msg-user">{msg.content}</div>
                </div>
              );
            }

            const planSnapshot = msg.tripData;
            const topFlight = planSnapshot?.flights?.[0];
            const topTransport = planSnapshot?.transport_options?.[0];
            const topStay = planSnapshot?.stays?.[0];
            const totalEst = planSnapshot?.cost_breakdown?.estimated_total;
            const currency = planSnapshot?.cost_breakdown?.currency || "USD";
            const fxRate = Number(
              planSnapshot?.cost_breakdown?.fx_rate_from_usd || 1
            );
            const selectableQuestions = (msg.questions || []).filter(
              (q) => q.options?.length > 0 || isBudgetClarification(q)
            );
            const selectableCount = selectableQuestions.length;
            const selectedCount = selectableQuestions.filter(
              (q) =>
                Boolean((draftAnswers[idx] || {})[q.field]) ||
                isBudgetClarification(q)
            ).length;
            const guardAlerts = (
              planSnapshot?.guardrail_report?.events || []
            ).filter(
              (evt) => evt.severity === "warning" || evt.severity === "blocked"
            );

            const destName =
              activeTripRequest?.destination || activeDestination || "Trip";

            // Extract pinnable place & stay cards from the trip snapshot
            const pinnableCards = [];
            if (planSnapshot) {
              (planSnapshot.stays || []).slice(0, 2).forEach((stay) => {
                const id = slugId("chat-stay", `${destName}-${stay.name}`);
                pinnableCards.push({
                  id,
                  name: stay.name,
                  title: stay.name,
                  subject: `${stay.name} ${destName}`,
                  place: destName,
                  kind: "stay",
                  neighborhood: stay.neighborhood || destName,
                  price: stay.price_per_night
                    ? `${formatCurrencyAmount(
                        convertUsdAmount(stay.price_per_night, {
                          displayCurrency: currency,
                          localCurrency: currency,
                          fxRate,
                        }),
                        currency
                      )}/nt`
                    : "",
                  note: stay.highlight || stay.description || "Recommended stay",
                  photoUrl: stay.photo_url || stay.image_url || "",
                });
              });

              (planSnapshot.itinerary || []).slice(0, 3).forEach((day) => {
                (day.activities || []).slice(0, 2).forEach((act) => {
                  if (pinnableCards.length >= 6) return;
                  const id = slugId("chat-place", `${destName}-${act.name}`);
                  pinnableCards.push({
                    id,
                    name: act.name,
                    title: act.name,
                    subject: `${act.name} ${destName}`,
                    place: destName,
                    kind: "place",
                    day: day.day || null,
                    time: act.time || null,
                    neighborhood: act.location || destName,
                    note: act.description || act.notes || "",
                    photoUrl: act.photo_url || act.image_url || "",
                  });
                });
              });
            }

            return (
              <div key={idx} className="planner-msg-assistant">
                <p className="planner-assistant-prose">{msg.content}</p>

                {msg.questions?.length ? (
                  <div className="planner-clarify-box">
                    {msg.questions.map((q) => {
                      const chosen = (draftAnswers[idx] || {})[q.field];
                      const isLatestCard = idx === messages.length - 1;
                      const useBudgetSlider = isBudgetClarification(q);
                      return (
                        <div key={q.field} className="planner-clarify-question">
                          <label>{q.question}</label>
                          {useBudgetSlider ? (
                            <div className="planner-budget-slider-box">
                              <div className="planner-budget-slider-head">
                                <div className="planner-budget-readout">
                                  <select
                                    className="planner-currency-select"
                                    value={sliderCfg.currency}
                                    disabled={sending || !isLatestCard}
                                    aria-label="Clarification budget currency"
                                    onChange={(event) => {
                                      const nextCode = event.target.value;
                                      onBudgetCurrencyChange?.(nextCode);
                                      const nextCfg = getBudgetSliderConfig(
                                        nextCode,
                                        { liveCurrency, liveFxRate }
                                      );
                                      const nextLocal = usdToSliderValue(
                                        budgetAmount,
                                        nextCfg
                                      );
                                      handleSelectOption(
                                        idx,
                                        q.field,
                                        mapSliderToOption(
                                          budgetAmount,
                                          nextLocal,
                                          nextCode,
                                          q.options
                                        )
                                      );
                                    }}
                                  >
                                    {currencyOptions.map((code) => (
                                      <option key={code} value={code}>
                                        {code}
                                      </option>
                                    ))}
                                  </select>
                                  <span className="planner-budget-amount tabular">
                                    {formatCurrencyAmount(
                                      localBudgetValue,
                                      sliderCfg.currency
                                    )}
                                  </span>
                                </div>
                                <span className="planner-budget-tier-badge">
                                  {budgetMeta.label}
                                </span>
                              </div>
                              <input
                                type="range"
                                className="planner-budget-range"
                                min={sliderCfg.min}
                                max={sliderCfg.max}
                                step={sliderCfg.step}
                                value={localBudgetValue}
                                disabled={sending || !isLatestCard}
                                aria-label="Target trip budget"
                                onChange={(event) => {
                                  const nextLocal = Number(event.target.value);
                                  const nextUsd = sliderValueToUsd(
                                    nextLocal,
                                    sliderCfg
                                  );
                                  onBudgetChange?.(nextUsd);
                                  handleSelectOption(
                                    idx,
                                    q.field,
                                    mapSliderToOption(
                                      nextUsd,
                                      nextLocal,
                                      sliderCfg.currency,
                                      q.options
                                    )
                                  );
                                }}
                              />
                              <div className="planner-budget-scale">
                                {scaleTicks.map((tick, tickIdx) => (
                                  <span key={tick}>
                                    {formatCurrencyAmount(
                                      tick,
                                      sliderCfg.currency
                                    )}
                                    {tickIdx === scaleTicks.length - 1
                                      ? "+"
                                      : ""}
                                  </span>
                                ))}
                              </div>
                            </div>
                          ) : q.options?.length ? (
                            <div
                              className="planner-followups-row"
                              style={{ marginTop: 0 }}
                            >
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
                        {destName} · {planSnapshot.itinerary?.length || 0} Days
                      </h3>
                      {totalEst !== undefined ? (
                        <span className="planner-spread-pill tabular">
                          Est. {formatCurrencyAmount(totalEst, currency)}
                        </span>
                      ) : null}
                    </div>

                    {guardAlerts.length > 0 ? (
                      <div
                        className="planner-guardrail-note"
                        style={{ marginBottom: 0 }}
                      >
                        {guardAlerts[0].message || guardAlerts[0].detail}
                      </div>
                    ) : null}

                    <div className="planner-plan-preview-stats">
                      {!topFlight && topTransport ? (
                        <div className="planner-stat-box">
                          <span>
                            {topTransport.mode} · {renderTrustLabel(topTransport, "Handoff")}
                          </span>
                          <strong>{topTransport.provider}</strong>
                        </div>
                      ) : (
                        <div className="planner-stat-box">
                          <span>
                            Flight · {renderTrustLabel(topFlight, "Estimated")}
                          </span>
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
                      )}
                      <div className="planner-stat-box">
                        <span>
                          Stay · {renderTrustLabel(topStay, "Estimated")}
                        </span>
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
                          {planSnapshot.booking_state?.status ===
                          "test_order_confirmed"
                            ? `Booked (${planSnapshot.booking_state.booking_reference})`
                            : "Awaiting your sign-off"}
                        </strong>
                      </div>
                    </div>

                    {pinnableCards.length > 0 ? (
                      <div className="planner-chat-pin-section">
                        <div className="planner-chat-pin-header">
                          <span className="planner-hand-tag">
                            tap ♥ to pin directly onto your Itinerary Board
                          </span>
                        </div>
                        <div className="planner-chat-pin-grid">
                          {pinnableCards.map((card) => {
                            const saved = isSaved(card.id, card.name);
                            return (
                              <div
                                key={card.id}
                                className="planner-chat-pin-card"
                              >
                                <div className="planner-chat-pin-copy">
                                  <span className="planner-chat-pin-kind">
                                    {card.kind === "stay"
                                      ? "Stay"
                                      : card.day || "Place"}
                                  </span>
                                  <strong>{card.name}</strong>
                                  {card.price || card.neighborhood ? (
                                    <span className="planner-chat-pin-sub">
                                      {card.price || card.neighborhood}
                                    </span>
                                  ) : null}
                                </div>
                                <SaveHeart
                                  item={card}
                                  saved={saved}
                                  onToggle={() => onToggleHeart?.(card)}
                                />
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    ) : null}

                    <div className="planner-chat-preview-footer">
                      <div className="planner-chat-preview-ctas">
                        <button
                          type="button"
                          className="planner-primary-pill"
                          onClick={onOpenItinerary}
                        >
                          <span>
                            View on Itinerary Board
                            {boardItems.length > 0
                              ? ` (${boardItems.length})`
                              : ""}
                          </span>
                          <ArrowRightIcon size={15} />
                        </button>
                        {onOpenBookings ? (
                          <button
                            type="button"
                            className="planner-primary-pill coral"
                            onClick={onOpenBookings}
                          >
                            <span>Bookings &amp; Approval</span>
                            <ArrowRightIcon size={15} />
                          </button>
                        ) : null}
                      </div>

                      <div
                        className="planner-followups-row"
                        style={{ marginTop: 0 }}
                      >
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
            <ProcessingPill
              label={liveStep || "Planning and checking options…"}
              className="planner-live-processing"
            />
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
                : boardItems.length > 0
                  ? `Ask about your ${boardItems.length} pinned ${activeDestination || "trip"} places…`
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
