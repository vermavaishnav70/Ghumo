import { useEffect, useState } from "react";
import AgenticBookingHub from "../AgenticBookingHub/index.jsx";
import Card from "../Common/Card/index.jsx";
import { ArrowRightIcon } from "../Common/Icons.jsx";

const UpArrowIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 19V5" />
    <path d="m6 11 6-6 6 6" />
  </svg>
);

const ItineraryView = ({
  heartedItems,
  activeTripRequest,
  activeTripData,
  hubTab,
  onHubTabChange,
  onToggleHeart,
  onSelectDetail,
  onGenerateFromHearts,
  onSelectOptions,
  onApproveBooking,
  onSubmitFeedback,
  onReshapePlan,
  onSaveTrip,
  onSwitchToExplore,
  onSwitchToChat,
  planningTrip,
  updatingOptions,
  approvingBooking,
  reshaping,
  savingTrip,
  saveMessage,
  itineraryError,
  isAuthenticated,
  isSignedIn,
}) => {
  const [reshapeInput, setReshapeInput] = useState("");
  const localCurrency = (activeTripData?.cost_breakdown?.currency || "USD").toUpperCase();
  const fxRate = Number(activeTripData?.cost_breakdown?.fx_rate_from_usd || 1);
  const [displayCurrency, setDisplayCurrency] = useState(localCurrency);

  useEffect(() => {
    setDisplayCurrency(localCurrency);
  }, [localCurrency]);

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

  return (
    <div>
      {itineraryError ? (
        <div className="planner-inline-error">{itineraryError}</div>
      ) : null}

      {heartedItems.length > 0 ? (
        <section className="planner-saved-tray" aria-label="Saved places from Explore">
          <div className="planner-saved-tray-head">
            <div>
              <h3>Saved Places &amp; Stays ({heartedItems.length})</h3>
              <span style={{ fontSize: "12.5px", color: "#777777" }}>
                Hearted from Explore — ready to weave into a live timetable
              </span>
            </div>
            <button
              type="button"
              className="planner-primary-pill coral"
              disabled={planningTrip}
              onClick={onGenerateFromHearts}
            >
              <span>
                {planningTrip
                  ? "Building plan…"
                  : activeTripData
                    ? "Rebuild Plan with Saved Items"
                    : "Generate Full Plan"}
              </span>
              <ArrowRightIcon size={14} />
            </button>
          </div>
          <div className="planner-saved-chips">
            {heartedItems.map((item) => (
              <span key={item.id} className="planner-saved-chip">
                <span
                  style={{ cursor: "pointer" }}
                  onClick={() => onSelectDetail(item)}
                >
                  {item.title}
                </span>
                <button
                  type="button"
                  aria-label={`Remove ${item.title}`}
                  onClick={() => onToggleHeart(item)}
                >
                  ×
                </button>
              </span>
            ))}
          </div>
        </section>
      ) : null}

      {!activeTripData ? (
        <div className="planner-itinerary-empty">
          <h1 className="planner-display-title" style={{ marginBottom: "14px" }}>
            Your itinerary
          </h1>
          <p>
            Tap the heart on any place or stay in Explore, or ask in Chat, and it
            lands here, ready to become a full day-by-day plan with verified booking
            checks.
          </p>
          <div
            style={{
              display: "flex",
              justifyContent: "center",
              gap: "10px",
              flexWrap: "wrap",
            }}
          >
            <button
              type="button"
              className="planner-primary-pill"
              onClick={onSwitchToExplore}
            >
              <span>Browse Explore</span>
              <ArrowRightIcon size={14} />
            </button>
            <button
              type="button"
              className="planner-followup-chip"
              onClick={onSwitchToChat}
            >
              Ask Chat Agent
            </button>
          </div>
        </div>
      ) : (
        <div>
          <div className="planner-itinerary-header">
            <div>
              <h1>
                {activeTripRequest?.destination || "Your"} ·{" "}
                {activeTripData.itinerary?.length ||
                  activeTripRequest?.number_of_days ||
                  3}{" "}
                Days
              </h1>
              <div className="planner-itinerary-sub tabular">
                {activeTripRequest?.origin ? `${activeTripRequest.origin} → ` : ""}
                {activeTripRequest?.destination || "Destination"} ·{" "}
                {activeTripRequest?.travelers || 1} traveler(s) ·{" "}
                {activeTripRequest?.budget || "Medium"} tier
              </div>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
              {saveMessage ? (
                <span style={{ fontSize: "12.5px", color: "#1d6b42", fontWeight: 600 }}>
                  {saveMessage}
                </span>
              ) : null}
              <button
                type="button"
                className="planner-primary-pill"
                disabled={savingTrip}
                onClick={onSaveTrip}
              >
                {savingTrip
                  ? "Saving…"
                  : isSignedIn
                    ? "Save to Account"
                    : "Sign In to Save"}
              </button>
            </div>
          </div>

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
            onDisplayCurrencyChange={setDisplayCurrency}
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
            <form className="planner-pill-composer" onSubmit={handleReshapeSubmit}>
              <input
                type="text"
                className="planner-pill-input"
                value={reshapeInput}
                onChange={(event) => setReshapeInput(event.target.value)}
                placeholder="Ask anything, or reshape the plan: slow down Day 2, swap dinner…"
                aria-label="Reshape active itinerary"
              />
              <button
                type="submit"
                className={`planner-coral-send ${reshapeInput.trim() ? "ready" : ""}`}
                disabled={reshaping || !reshapeInput.trim()}
                aria-label="Reshape itinerary"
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

export default ItineraryView;
