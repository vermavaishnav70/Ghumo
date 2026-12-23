import { useEffect, useState } from "react";
import AgenticBookingHub from "../AgenticBookingHub/index.jsx";
import Card from "../Common/Card/index.jsx";
import { ArrowRightIcon } from "../Common/Icons.jsx";
import { ProcessingPill } from "./ScrapbookPrimitives.jsx";
import {
  BUDGET_CURRENCIES,
  describeBudgetTierFromUsd,
  formatCurrencyAmount,
  getBudgetSliderConfig,
  sliderValueToUsd,
  usdToSliderValue,
} from "../../utils/currency.js";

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

const BookingsView = ({
  boardItems = [],
  activeDestination = "",
  dates = "",
  budgetAmount = 1200,
  budgetCurrency = "USD",
  onBudgetChange,
  onBudgetCurrencyChange,
  activeTripRequest,
  activeTripData,
  hubTab,
  onHubTabChange,
  onToggleHeart,
  onSelectDetail,
  onOpenItinerary,
  onSelectOptions,
  onApproveBooking,
  onSubmitFeedback,
  onReshapePlan,
  onSaveTrip,
  onSwitchToExplore,
  onSwitchToChat,
  onSwitchToItinerary,
  updatingOptions,
  approvingBooking,
  reshaping,
  savingTrip,
  saveMessage,
  bookingsError,
  isAuthenticated,
  isSignedIn,
}) => {
  const [reshapeInput, setReshapeInput] = useState("");
  const localCurrency = (
    activeTripData?.cost_breakdown?.currency || budgetCurrency || "USD"
  ).toUpperCase();
  const fxRate = Number(activeTripData?.cost_breakdown?.fx_rate_from_usd || 1);
  const [displayCurrency, setDisplayCurrency] = useState(
    String(budgetCurrency || localCurrency).toUpperCase()
  );

  useEffect(() => {
    setDisplayCurrency(String(budgetCurrency || localCurrency).toUpperCase());
  }, [budgetCurrency, localCurrency]);

  const handleCurrencyChange = (nextCurrency) => {
    const code = String(nextCurrency || "USD").toUpperCase();
    setDisplayCurrency(code);
    onBudgetCurrencyChange?.(code);
  };

  const handleReshapeSubmit = async (event) => {
    event.preventDefault();
    const trimmed = reshapeInput.trim();
    if (!trimmed || reshaping) return;
    if (isAuthenticated) {
      setReshapeInput("");
    }
    const sent = await onReshapePlan(trimmed);
    if (sent) {
      setReshapeInput("");
    }
  };

  const handleGoToItinerary = () => {
    if (onOpenItinerary) {
      onOpenItinerary();
    } else if (onSwitchToItinerary) {
      onSwitchToItinerary();
    }
  };

  const stayCount = boardItems.filter((item) => item.kind === "stay").length;
  const placeCount = boardItems.length - stayCount;

  const sliderCfg = getBudgetSliderConfig(displayCurrency, {
    liveCurrency: activeTripData?.cost_breakdown?.currency || null,
    liveFxRate: fxRate,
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

  const tripTitle =
    activeTripRequest?.destination || activeDestination || "Your Trip";
  const dayCount =
    activeTripData?.itinerary?.length ||
    activeTripRequest?.number_of_days ||
    null;

  return (
    <div className="planner-bookings-view">
      {bookingsError ? (
        <div className="planner-inline-error">{bookingsError}</div>
      ) : null}

      {/* Top Pure-White Scrapbook Summary Header Strip */}
      <header className="planner-bookings-hero-strip">
        <div className="planner-bookings-hero-copy">
          <span className="planner-hand-tag">
            flights · stays · transit · approval
          </span>
          <h1 className="planner-bookings-title">
            {activeTripData
              ? `${tripTitle}${dayCount ? ` · ${dayCount} Days` : ""}`
              : "Bookings & Budget"}
          </h1>
          <div className="planner-bookings-meta tabular">
            {activeTripRequest?.origin ? (
              <span>{activeTripRequest.origin} → </span>
            ) : null}
            <span>{tripTitle}</span>
            {dates ? <span className="planner-meta-pill">{dates}</span> : null}
            {activeTripRequest?.travelers ? (
              <span className="planner-meta-pill">
                {activeTripRequest.travelers}{" "}
                {activeTripRequest.travelers === 1 ? "traveler" : "travelers"}
              </span>
            ) : null}
            <span className="planner-meta-pill highlight">
              Target {formatCurrencyAmount(localBudgetValue, sliderCfg.currency)}
            </span>
          </div>
        </div>

        <div className="planner-bookings-header-actions">
          {saveMessage ? (
            <span className="planner-save-status">{saveMessage}</span>
          ) : null}
          <button
            type="button"
            className="planner-followup-chip"
            onClick={handleGoToItinerary}
          >
            <span>
              Open Itinerary Board
              {boardItems.length > 0 ? ` (${boardItems.length})` : ""}
            </span>
            <ArrowRightIcon size={13} />
          </button>
          {activeTripData ? (
            <button
              type="button"
              className="planner-primary-pill"
              disabled={savingTrip}
              onClick={onSaveTrip}
            >
              {savingTrip
                ? "Saving…"
                : isSignedIn
                  ? "Save Trip"
                  : "Sign In to Save"}
            </button>
          ) : null}
        </div>
      </header>

      {/* Currency-Aware Budget Slider Card */}
      <section
        className="planner-bookings-budget-card"
        aria-label="Trip budget slider"
      >
        <div className="planner-budget-slider-head">
          <div>
            <div className="planner-bookings-budget-label-row">
              <span className="planner-hand-tag">target spend</span>
              <span className="planner-amber-note">
                step {formatCurrencyAmount(sliderCfg.step, sliderCfg.currency)}
              </span>
            </div>
            <div className="planner-bookings-hint">
              Slide to tune your budget across flights, hotels, and local
              transit
            </div>
          </div>
          <div className="planner-budget-readout">
            <select
              className="planner-currency-select"
              value={sliderCfg.currency}
              aria-label="Budget currency"
              onChange={(event) => handleCurrencyChange(event.target.value)}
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
          aria-label="Target trip budget"
          onChange={(event) => {
            const nextLocal = Number(event.target.value);
            onBudgetChange?.(sliderValueToUsd(nextLocal, sliderCfg));
          }}
        />
        <div className="planner-budget-scale">
          {scaleTicks.map((tick, tickIdx) => (
            <span key={tick}>
              {formatCurrencyAmount(tick, sliderCfg.currency)}
              {tickIdx === scaleTicks.length - 1 && sliderCfg.currency !== "INR"
                ? "+"
                : ""}
            </span>
          ))}
        </div>
      </section>

      {/* Moodboard Bridge Card (routes directly to /itinerary, never fires LLM) */}
      {boardItems.length > 0 ? (
        <section
          className="planner-saved-tray planner-bookings-board-bridge"
          aria-label="Itinerary moodboard items"
        >
          <div className="planner-saved-tray-head">
            <div>
              <div className="planner-bookings-kicker">
                pinned on your itinerary board
                {activeDestination ? ` · ${activeDestination}` : ""}
              </div>
              <h3>
                {boardItems.length}{" "}
                {boardItems.length === 1 ? "saved stop" : "saved stops"}
                {stayCount > 0 || placeCount > 0 ? (
                  <span className="planner-bookings-counts">
                    {" "}
                    ({placeCount} {placeCount === 1 ? "place" : "places"}
                    {stayCount > 0
                      ? `, ${stayCount} ${stayCount === 1 ? "stay" : "stays"}`
                      : ""}
                    )
                  </span>
                ) : null}
              </h3>
              <span className="planner-bookings-hint">
                Open the 2D canvas to drag cards across days or refine your
                route.
              </span>
            </div>
            <div className="planner-bookings-bridge-actions">
              <button
                type="button"
                className="planner-primary-pill coral"
                onClick={handleGoToItinerary}
              >
                <span>Open Itinerary Board</span>
                <ArrowRightIcon size={14} />
              </button>
            </div>
          </div>

          <div className="planner-saved-chips">
            {boardItems.map((item) => {
              const label = item.name || item.title || "Saved place";
              return (
                <span key={item.id} className="planner-saved-chip">
                  {item.day ? (
                    <span className="planner-saved-chip-day">{item.day}</span>
                  ) : null}
                  <span
                    className="planner-saved-chip-label"
                    onClick={() => onSelectDetail?.(item)}
                  >
                    {label}
                  </span>
                  <button
                    type="button"
                    aria-label={`Remove ${label}`}
                    onClick={() => onToggleHeart?.(item)}
                  >
                    ×
                  </button>
                </span>
              );
            })}
          </div>
        </section>
      ) : null}

      {!activeTripData ? (
        <section className="planner-bookings-empty-card">
          <div className="planner-bookings-empty-head">
            <span className="planner-hand-tag">ready when you are</span>
            <h2>Compare live flights, stays &amp; transit in one place</h2>
            <p>
              {boardItems.length > 0
                ? "Your stops are saved on the Itinerary Board. Arrange your days on the board or ask Ghumo in Chat to pull live flight, hotel, and transit options."
                : "Heart places in Explore, organize them on your Itinerary Board, or ask Ghumo in Chat to unlock side-by-side bookings with Duffel approval checks."}
            </p>
          </div>

          <div className="planner-bookings-steps-grid">
            <div className="planner-bookings-step">
              <span className="planner-bookings-step-num">01</span>
              <strong>Collect in Explore</strong>
              <p>Heart neighborhoods, sights, and stays onto your moodboard.</p>
            </div>
            <div className="planner-bookings-step">
              <span className="planner-bookings-step-num">02</span>
              <strong>Arrange on Itinerary</strong>
              <p>Cluster places by day on the 2D canvas without leaving flow.</p>
            </div>
            <div className="planner-bookings-step">
              <span className="planner-bookings-step-num">03</span>
              <strong>Compare &amp; Approve</strong>
              <p>Ask Chat for live quotes, compare options, and sign off here.</p>
            </div>
          </div>

          <div className="planner-bookings-empty-actions">
            <button
              type="button"
              className="planner-primary-pill coral"
              onClick={handleGoToItinerary}
            >
              <span>Open Itinerary Board</span>
              <ArrowRightIcon size={14} />
            </button>
            <button
              type="button"
              className="planner-primary-pill"
              onClick={onSwitchToChat}
            >
              <span>Plan in Chat</span>
              <ArrowRightIcon size={14} />
            </button>
            <button
              type="button"
              className="planner-followup-chip"
              onClick={onSwitchToExplore}
            >
              Browse Explore
            </button>
          </div>
        </section>
      ) : (
        <div className="planner-bookings-hub-wrap">
          <AgenticBookingHub
            data={activeTripData}
            activeTab={hubTab}
            onTabChange={onHubTabChange}
            onSelectOptions={onSelectOptions}
            onApproveBooking={onApproveBooking}
            onSubmitFeedback={onSubmitFeedback}
            updatingOptions={updatingOptions}
            approvingBooking={approvingBooking}
            displayCurrency={displayCurrency}
            onDisplayCurrencyChange={handleCurrencyChange}
          >
            <div className="cards-wrapper">
              {(activeTripData.itinerary || []).map((dayItem, index) => (
                <Card
                  itinerary={dayItem}
                  key={dayItem.day || index}
                  currency={displayCurrency}
                  fxRate={displayCurrency === "USD" ? 1 : fxRate}
                />
              ))}
            </div>
          </AgenticBookingHub>

          <div className="planner-bottom-dock">
            {reshaping || updatingOptions ? (
              <div style={{ display: "flex", justifyContent: "center", marginBottom: "10px" }}>
                <ProcessingPill
                  label={
                    reshaping
                      ? "Reshaping your plan & options…"
                      : "Updating selections…"
                  }
                  variant="pen"
                />
              </div>
            ) : null}
            <form
              className="planner-pill-composer"
              onSubmit={handleReshapeSubmit}
            >
              <input
                type="text"
                className="planner-pill-input"
                value={reshapeInput}
                onChange={(event) => setReshapeInput(event.target.value)}
                placeholder="Reshape bookings or timetable: swap to a quieter hotel, slow down Day 2…"
                aria-label="Reshape active booking plan"
              />
              <button
                type="submit"
                className={`planner-coral-send ${reshapeInput.trim() ? "ready" : ""}`}
                disabled={reshaping || !reshapeInput.trim()}
                aria-label="Reshape booking plan"
              >
                {reshaping ? "…" : <UpArrowIcon />}
              </button>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};

export default BookingsView;
