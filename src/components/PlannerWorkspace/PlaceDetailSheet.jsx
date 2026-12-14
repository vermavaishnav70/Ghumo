import { useEffect } from "react";
import { ExternalLinkIcon } from "../Common/Icons.jsx";

const isSafeHttpUrl = (value) =>
  typeof value === "string" && /^https?:\/\//i.test(value.trim());

const PlaceDetailSheet = ({
  item,
  isHearted,
  onToggleHeart,
  onClose,
  onBuildTripFromItem,
}) => {
  useEffect(() => {
    if (!item) return undefined;
    const handleKeyDown = (event) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [item, onClose]);

  if (!item) return null;

  const isStay = item.kind === "stay";

  return (
    <div
      className="planner-sheet-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={item.title}
      onClick={onClose}
    >
      <div
        className="planner-sheet-modal"
        onClick={(event) => event.stopPropagation()}
      >
        <button
          type="button"
          className="planner-sheet-close"
          onClick={onClose}
          aria-label="Close detail sheet"
        >
          ×
        </button>

        <div className="planner-spread-eyebrow">
          <span>{isStay ? "Stay Candidate" : "Curated Place"}</span>
          {item.neighborhood ? (
            <span className="planner-spread-pill">{item.neighborhood}</span>
          ) : null}
          <span className="planner-trust-tag">
            {item.trust_level === "HANDOFF"
              ? "Provider Handoff"
              : "Estimated · Live check at booking"}
          </span>
        </div>

        <h2 className="planner-spread-headline" style={{ fontSize: "26px" }}>
          {item.title}
        </h2>
        {item.subtitle ? (
          <p style={{ margin: "0 0 8px", color: "#555555", fontSize: "14px" }}>
            {item.subtitle}
          </p>
        ) : null}

        <div className="planner-sheet-bento">
          <div
            className="planner-sheet-bento-card"
            style={{ background: item.accent || "#F7E7E4" }}
          >
            <span>{isStay ? "Cancellation / Terms" : "Best Window"}</span>
            <strong>{item.best_hour || "Flexible"}</strong>
          </div>
          <div
            className="planner-sheet-bento-card"
            style={{ background: "#F7F7F7" }}
          >
            <span>{item.estimated_price ? "Indicative Rate" : "Area"}</span>
            <strong>{item.estimated_price || item.neighborhood || "Central"}</strong>
          </div>
        </div>

        <p style={{ margin: 0, fontSize: "15px", lineHeight: 1.65, color: "#333333" }}>
          {item.note ||
            "Add this stop to your Itinerary to weave it into a day-by-day plan."}
        </p>

        <div className="planner-sheet-actions">
          <button
            type="button"
            className={`planner-primary-pill ${isHearted ? "coral" : ""}`}
            onClick={() => onToggleHeart(item)}
          >
            <span>{isHearted ? "♥ Saved in Itinerary" : "♡ Save to Itinerary"}</span>
          </button>

          {onBuildTripFromItem ? (
            <button
              type="button"
              className="planner-followup-chip"
              onClick={() => {
                onClose();
                onBuildTripFromItem(item);
              }}
            >
              Plan around this →
            </button>
          ) : null}

          {isSafeHttpUrl(item.provider_url) ? (
            <a
              href={item.provider_url}
              target="_blank"
              rel="noopener noreferrer"
              className="planner-followup-chip"
              style={{ textDecoration: "none", display: "inline-flex", alignItems: "center", gap: "6px" }}
            >
              <span>Check live availability</span>
              <ExternalLinkIcon size={12} />
            </a>
          ) : null}
        </div>
      </div>
    </div>
  );
};

export default PlaceDetailSheet;
