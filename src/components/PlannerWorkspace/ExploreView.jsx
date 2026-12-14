import { useState } from "react";
import { ArrowRightIcon } from "../Common/Icons.jsx";

const EXPLORE_STARTERS = [
  {
    id: "kyoto",
    title: "Kyoto",
    subtitle: "Cedar lanes & quiet tea",
    query: "Kyoto in autumn",
    tint: "#F7E7E4",
    glyph: (
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M4 7h16" />
        <path d="M6 10h12" />
        <path d="M8 7v12M16 7v12" />
        <path d="M12 7v3" />
      </svg>
    ),
  },
  {
    id: "lisbon",
    title: "Lisbon",
    subtitle: "Tiles, trams & Atlantic light",
    query: "Lisbon long weekend",
    tint: "#E8EFF6",
    glyph: (
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="6" y="7" width="12" height="10" rx="2.5" />
        <path d="M6 12h12" />
        <path d="M10 4h4" />
        <path d="M8 20h8" />
      </svg>
    ),
  },
  {
    id: "cusco",
    title: "Cusco",
    subtitle: "Sacred Valley & stone paths",
    query: "Cusco and Sacred Valley",
    tint: "#EAEFE7",
    glyph: (
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="m3 19 6-9 4 5 3-4 5 8H3Z" />
      </svg>
    ),
  },
  {
    id: "istanbul",
    title: "Istanbul",
    subtitle: "Ferry horns & painted domes",
    query: "Istanbul Bosphorus guide",
    tint: "#F6EFE2",
    glyph: (
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M5 19h14" />
        <path d="M7 19v-6a5 5 0 0 1 10 0v6" />
        <path d="M12 4v4" />
      </svg>
    ),
  },
  {
    id: "goa",
    title: "Goa",
    subtitle: "Laterite lanes & slow coves",
    query: "South Goa slow escape",
    tint: "#E7F0F5",
    glyph: (
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M3 17c2.5-1.5 5-1.5 7.5 0s5 1.5 7.5 0 3-1 3-1" />
        <circle cx="12" cy="9" r="3.5" />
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

const ExploreView = ({
  ambientWeather,
  spreads,
  exploring,
  exploreError,
  heartedIds,
  isAuthenticated,
  onExplore,
  onToggleHeart,
  onSelectDetail,
  onBuildFullPlan,
  planningTrip,
}) => {
  const [query, setQuery] = useState("");

  const handleSubmit = async (event) => {
    event.preventDefault();
    const trimmed = query.trim();
    if (!trimmed || exploring) return;
    if (isAuthenticated) {
      setQuery("");
    }
    const ok = await onExplore(trimmed);
    if (ok) {
      setQuery("");
    }
  };

  return (
    <div>
      <p className="planner-ambient-line">
        <span className="planner-ambient-dot" aria-hidden="true" />
        <span>{ambientWeather?.line || "Checking the sky where you are…"}</span>
      </p>

      <form className="planner-editorial-composer" onSubmit={handleSubmit}>
        <input
          type="text"
          className="planner-editorial-input"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Write a place, a mood, a month…"
          aria-label="Explore a destination or mood"
        />
        <button
          type="submit"
          className={`planner-coral-send ${query.trim() ? "ready" : ""}`}
          disabled={exploring || !query.trim()}
          aria-label="Explore destination"
        >
          {exploring ? "…" : <UpArrowIcon />}
        </button>
      </form>

      {exploreError ? (
        <div className="planner-inline-error">{exploreError}</div>
      ) : null}

      <div className="planner-starter-grid" aria-label="Destination starters">
        {EXPLORE_STARTERS.map((starter) => (
          <button
            key={starter.id}
            type="button"
            className="planner-starter-card"
            disabled={exploring}
            onClick={() => onExplore(starter.query)}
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

      {spreads.length > 0 ? (
        <div className="planner-spreads-stack">
          {spreads.map((spread, index) => (
            <article
              key={`${spread.destination}-${index}`}
              className="planner-spread-card"
            >
              <div className="planner-spread-eyebrow">
                <span>{spread.region_label || spread.destination}</span>
                {spread.season_note ? (
                  <span className="planner-spread-pill">{spread.season_note}</span>
                ) : null}
              </div>

              <h2 className="planner-spread-headline">{spread.headline}</h2>
              <p className="planner-spread-lead">{spread.editorial_lead}</p>

              {spread.guardrail_notes?.length ? (
                <div className="planner-guardrail-note">
                  {spread.guardrail_notes.join(" ")}
                </div>
              ) : null}

              {spread.places?.length ? (
                <>
                  <div className="planner-section-caption">
                    Places & corners — click to inspect or ♥ save
                  </div>
                  <div className="planner-places-grid">
                    {spread.places.map((place) => {
                      const isHearted = heartedIds.has(place.id);
                      return (
                        <div
                          key={place.id}
                          role="button"
                          tabIndex={0}
                          className="planner-place-tile"
                          onClick={() => onSelectDetail(place)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              onSelectDetail(place);
                            }
                          }}
                        >
                          <span
                            className="planner-place-swatch"
                            style={{ background: place.accent || "#F7E7E4" }}
                          />
                          <div className="planner-place-title">{place.title}</div>
                          <div className="planner-place-sub">{place.subtitle}</div>
                          <div className="planner-place-meta">
                            {place.neighborhood ? (
                              <span>{place.neighborhood}</span>
                            ) : null}
                            {place.best_hour ? <span>· {place.best_hour}</span> : null}
                          </div>
                          <button
                            type="button"
                            className={`planner-heart-btn ${isHearted ? "hearted" : ""}`}
                            aria-label={
                              isHearted
                                ? `Remove ${place.title} from itinerary`
                                : `Save ${place.title} to itinerary`
                            }
                            onClick={(event) => {
                              event.stopPropagation();
                              onToggleHeart(place);
                            }}
                          >
                            {isHearted ? "♥" : "♡"}
                          </button>
                        </div>
                      );
                    })}
                  </div>
                </>
              ) : null}

              {spread.stays?.length ? (
                <>
                  <div className="planner-section-caption">
                    Stay candidates — honest market estimates
                  </div>
                  <div className="planner-places-grid">
                    {spread.stays.map((stay) => {
                      const isHearted = heartedIds.has(stay.id);
                      return (
                        <div
                          key={stay.id}
                          role="button"
                          tabIndex={0}
                          className="planner-place-tile"
                          onClick={() => onSelectDetail(stay)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              onSelectDetail(stay);
                            }
                          }}
                        >
                          <div className="planner-place-title">{stay.title}</div>
                          <div className="planner-place-sub">{stay.subtitle}</div>
                          <div className="planner-place-meta">
                            {stay.estimated_price ? (
                              <strong>{stay.estimated_price}</strong>
                            ) : null}
                            <span className="planner-trust-tag">
                              {stay.trust_level === "HANDOFF"
                                ? "Provider Handoff"
                                : "Estimated"}
                            </span>
                          </div>
                          <button
                            type="button"
                            className={`planner-heart-btn ${isHearted ? "hearted" : ""}`}
                            aria-label={
                              isHearted
                                ? `Remove ${stay.title} from itinerary`
                                : `Save ${stay.title} to itinerary`
                            }
                            onClick={(event) => {
                              event.stopPropagation();
                              onToggleHeart(stay);
                            }}
                          >
                            {isHearted ? "♥" : "♡"}
                          </button>
                        </div>
                      );
                    })}
                  </div>
                </>
              ) : null}

              <div className="planner-spread-actions">
                <button
                  type="button"
                  className="planner-primary-pill"
                  disabled={planningTrip}
                  onClick={() => onBuildFullPlan(spread.suggested_trip_request)}
                >
                  <span>
                    {planningTrip
                      ? "Preparing itinerary…"
                      : `Build ${spread.suggested_trip_request?.number_of_days || 4}-Day Plan`}
                  </span>
                  <ArrowRightIcon size={15} />
                </button>
              </div>

              {spread.follow_ups?.length ? (
                <div className="planner-followups-row">
                  <span style={{ fontSize: "12px", color: "#8c8c8c", fontWeight: 600 }}>
                    Where next?
                  </span>
                  {spread.follow_ups.map((chip) => (
                    <button
                      key={chip}
                      type="button"
                      className="planner-followup-chip"
                      disabled={exploring}
                      onClick={() => onExplore(chip)}
                    >
                      {chip}
                    </button>
                  ))}
                </div>
              ) : null}
            </article>
          ))}
        </div>
      ) : null}
    </div>
  );
};

export default ExploreView;
