import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowRightIcon } from "../Common/Icons.jsx";
import DatePickerSpread from "./DatePickerSpread.jsx";
import RouteMapSpread from "./RouteMapSpread.jsx";
import {
  HandNote,
  MarkedText,
  SaveHeart,
  usePhoto,
} from "./ScrapbookPrimitives.jsx";
import "./scrapbook.css";

const EXPLORE_STARTERS = [
  {
    id: "kyoto",
    title: "Kyoto",
    subtitle: "Cedar lanes, moss temples & quiet matcha",
    query: "Kyoto in autumn",
    tag: "oct – nov",
    tint: "#FAF0EC",
    tilt: -1.4,
    art: (
      <svg width="64" height="64" viewBox="0 0 64 64" fill="none" stroke="#2D2624" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M10 20 C 22 17, 42 17, 54 20" stroke="#FF5364" strokeWidth="2.4" />
        <path d="M14 27 H 50" />
        <path d="M21 20 V 50" />
        <path d="M43 20 V 50" />
        <path d="M32 20 V 27" />
        <path d="M16 50 H 26 M 38 50 H 48" />
      </svg>
    ),
  },
  {
    id: "lisbon",
    title: "Lisbon",
    subtitle: "Azulejo tiles, hill trams & Atlantic light",
    query: "Lisbon long weekend",
    tag: "may – jun",
    tint: "#EEF3F9",
    tilt: 1.2,
    art: (
      <svg width="64" height="64" viewBox="0 0 64 64" fill="none" stroke="#2D2624" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="17" y="18" width="30" height="26" rx="5" fill="#FFF7D6" />
        <path d="M17 31 H 47" />
        <path d="M25 18 V 31 M 39 18 V 31" />
        <path d="M26 12 H 38 M 32 12 V 18" />
        <circle cx="24" cy="48" r="2.5" fill="#2D2624" />
        <circle cx="40" cy="48" r="2.5" fill="#2D2624" />
        <path d="M12 52 H 52" strokeDasharray="3 3" opacity="0.5" />
      </svg>
    ),
  },
  {
    id: "cusco",
    title: "Cusco",
    subtitle: "Sacred Valley terraces & high-altitude stone",
    query: "Cusco and Sacred Valley",
    tag: "apr – sep",
    tint: "#EEF4EC",
    tilt: -0.9,
    art: (
      <svg width="64" height="64" viewBox="0 0 64 64" fill="none" stroke="#2D2624" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M8 48 L 24 22 L 35 37 L 44 26 L 56 48 Z" fill="#FFFFFF" />
        <path d="M18 32 L 24 29 L 29 33" opacity="0.6" />
        <circle cx="46" cy="16" r="5" fill="#FFE47A" stroke="#FEB600" />
        <path d="M14 48 H 50" />
      </svg>
    ),
  },
  {
    id: "istanbul",
    title: "Istanbul",
    subtitle: "Bosphorus ferries, tea glasses & painted domes",
    query: "Istanbul Bosphorus guide",
    tag: "sep – oct",
    tint: "#F9F3E7",
    tilt: 1.5,
    art: (
      <svg width="64" height="64" viewBox="0 0 64 64" fill="none" stroke="#2D2624" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M14 46 H 50" />
        <path d="M20 46 V 33 A 12 12 0 0 1 44 33 V 46" fill="#FFFFFF" />
        <path d="M32 14 V 21" />
        <path d="M15 46 V 26 L 17 22 L 19 26 V 46" />
        <path d="M45 46 V 26 L 47 22 L 49 26 V 46" />
        <path d="M10 52 C 18 49, 26 55, 34 52 C 42 49, 48 54, 54 52" stroke="#5B86A8" />
      </svg>
    ),
  },
];

const POLAROID_TILTS = [-2.1, 1.7, -1.3, 2.0, -1.6, 1.4];

const DATE_INTENT_RE =
  /\b(when|date|dates|season|month|weather|spring|summer|autumn|fall|winter|bloom|blossom|foliage|rain|monsoon|january|february|march|april|may|june|july|august|september|october|november|december)\b/i;

function shouldShowDatePicker(
  spread,
  spreadIndex,
  allSpreads,
  selectedDates,
  activeDateSpreadKey
) {
  const spreadKey = `${spread?.destination || "spread"}-${spreadIndex}`;
  const queryText = `${spread?.query || ""} ${spread?.prompt || ""}`.trim();
  if (DATE_INTENT_RE.test(queryText)) {
    return true;
  }
  if (activeDateSpreadKey === spreadKey) {
    return true;
  }
  if (selectedDates && String(selectedDates).trim()) {
    return false;
  }
  const destKey = (spread?.destination || "").trim().toLowerCase();
  if (!destKey) return spreadIndex === 0;
  const firstIndexForDest = allSpreads.findIndex(
    (s) => (s?.destination || "").trim().toLowerCase() === destKey
  );
  return firstIndexForDest === spreadIndex;
}

function GeneralAnswerPopup({ generalAnswer, onDismiss, onExplore }) {
  if (!generalAnswer || !generalAnswer.answer) return null;
  const chips =
    generalAnswer.followUps ||
    generalAnswer.follow_ups ||
    ["Kyoto in autumn", "Lisbon long weekend", "Cusco and Sacred Valley"];

  return (
    <aside
      className="sb-general-answer-card"
      role="dialog"
      aria-label="Explore note"
    >
      <div className="sb-ga-head">
        <HandNote
          text={generalAnswer.query ? `re: ${generalAnswer.query}` : "Quick note"}
          color="#FF5364"
          tilt={-1.5}
        />
        <button
          type="button"
          className="sb-ga-close"
          onClick={() => onDismiss?.()}
          aria-label="Close note"
        >
          ×
        </button>
      </div>
      <p className="sb-ga-body">{generalAnswer.answer}</p>
      {Array.isArray(chips) && chips.length > 0 ? (
        <div className="sb-ga-chips">
          {chips.slice(0, 4).map((chip) => (
            <button
              key={chip}
              type="button"
              className="sb-followup-chip"
              onClick={() => {
                onDismiss?.();
                onExplore?.(chip);
              }}
            >
              {chip}
            </button>
          ))}
        </div>
      ) : null}
    </aside>
  );
}

function UpArrowIcon() {
  return (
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
}

function ChevronIcon({ dir = "right" }) {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {dir === "left" ? (
        <path d="m15 18-6-6 6-6" />
      ) : (
        <path d="m9 18 6-6-6-6" />
      )}
    </svg>
  );
}

function HeroSpread({
  spread,
  spreadIndex,
  onBuildFullPlan,
  planningTrip,
}) {
  const heroPhoto = usePhoto(
    spread.destination || spread.headline,
    "scene",
    spread.hero_photo_url || ""
  );

  return (
    <article
      className="sb-spread sb-spread-hero"
      data-spread-turn={spreadIndex}
      aria-label={`${spread.destination} cover spread`}
    >
      <div className="sb-hero-editorial">
        <div>
          <div className="sb-spread-kicker">
            <span>
              {String(spreadIndex + 1).padStart(2, "0")} ·{" "}
              {spread.region_label || spread.destination}
            </span>
            {spread.season_note ? (
              <span className="sb-spread-pill">{spread.season_note}</span>
            ) : null}
          </div>

          <div className="sb-hero-prompt-note">
            <HandNote
              text={
                spread.query ||
                spread.prompt ||
                `moodboard for ${spread.destination}`
              }
              color="#FF5364"
              tilt={-2}
            />
          </div>

          <h2 className="sb-hero-headline">
            <MarkedText text={spread.headline} stroke="#FFE47A" />
          </h2>

          <p className="sb-hero-lead">{spread.editorial_lead}</p>

          {spread.guardrail_notes?.length ? (
            <div className="sb-hero-guardrail">
              {spread.guardrail_notes.join(" ")}
            </div>
          ) : null}
        </div>

        <div className="sb-hero-cta-row">
          {spread.suggested_trip_request && onBuildFullPlan ? (
            <button
              type="button"
              className="sb-btn-primary"
              disabled={planningTrip}
              onClick={() => onBuildFullPlan(spread.suggested_trip_request)}
            >
              <span>
                {planningTrip
                  ? "Preparing itinerary…"
                  : `Build ${
                      spread.suggested_trip_request?.number_of_days || 4
                    }-Day Plan`}
              </span>
              <ArrowRightIcon size={14} />
            </button>
          ) : null}
          {spread.weather_hint ? (
            <span className="sb-spread-pill">{spread.weather_hint}</span>
          ) : null}
        </div>
      </div>

      <div className="sb-hero-photo-pane">
        {heroPhoto ? (
          <img src={heroPhoto} alt={spread.destination || spread.headline} />
        ) : (
          <div className="sb-photo-fallback">
            <span className="sb-photo-fallback-title">
              {spread.destination}
            </span>
            <HandNote text="developing cover print…" tilt={-2} />
          </div>
        )}

        {spread.hero_note || spread.season_note ? (
          <div className="sb-hero-pen-caption">
            <HandNote
              text={spread.hero_note || spread.season_note}
              color="#2A2724"
              tilt={-1}
            />
          </div>
        ) : null}
      </div>
    </article>
  );
}

function PolaroidCard({
  place,
  destination,
  index,
  saved,
  onToggleHeart,
  onSelectDetail,
}) {
  const subject =
    place.subject ||
    `${place.title || place.name || ""} ${destination || ""}`.trim();
  const photoUrl = usePhoto(
    subject,
    "named",
    place.photo_url || place.photoUrl || ""
  );

  const enrichedItem = useMemo(
    () => ({
      ...place,
      name: place.name || place.title,
      title: place.title || place.name,
      photoUrl: photoUrl || place.photoUrl || place.photo_url || "",
      photo_url: photoUrl || place.photo_url || place.photoUrl || "",
    }),
    [place, photoUrl]
  );

  const tilt = POLAROID_TILTS[index % POLAROID_TILTS.length];
  const highlightText = place.highlight
    ? `==${place.highlight}==`
    : place.subtitle || "";

  return (
    <div
      role="button"
      tabIndex={0}
      className="sb-polaroid-card"
      style={{ transform: `rotate(${tilt}deg)` }}
      onClick={() => onSelectDetail?.(enrichedItem)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelectDetail?.(enrichedItem);
        }
      }}
    >
      <div className="sb-polaroid-photo">
        {photoUrl ? (
          <img
            src={photoUrl}
            alt={enrichedItem.title}
            loading="lazy"
          />
        ) : (
          <div
            className="sb-photo-fallback"
            style={{
              background: place.accent
                ? `linear-gradient(145deg, ${place.accent} 0%, #f5f3ef 100%)`
                : undefined,
            }}
          >
            <HandNote text={enrichedItem.title} tilt={-2} />
          </div>
        )}
        <div className="sb-polaroid-heart">
          <SaveHeart
            item={enrichedItem}
            saved={saved}
            onToggle={onToggleHeart}
          />
        </div>
      </div>

      <h4 className="sb-polaroid-title">{enrichedItem.title}</h4>
      {highlightText ? (
        <p className="sb-polaroid-sub">
          <MarkedText text={highlightText} stroke="#FFE47A" />
        </p>
      ) : null}

      <div className="sb-polaroid-meta">
        <span>
          {place.neighborhood || destination}
          {place.best_hour ? ` · ${place.best_hour}` : ""}
        </span>
        {place.note ? (
          <HandNote
            text={
              place.note.length > 34
                ? `${place.note.slice(0, 32).trim()}…`
                : place.note
            }
            tilt={tilt > 0 ? -1.5 : 1.5}
            color="#5A554F"
          />
        ) : null}
      </div>
    </div>
  );
}

function StayCard({
  stay,
  destination,
  isTopPick,
  saved,
  onToggleHeart,
  onSelectDetail,
}) {
  const subject =
    stay.subject ||
    `${stay.title || stay.name || ""} hotel ${destination || ""}`.trim();
  const photoUrl = usePhoto(
    subject,
    "named",
    stay.photo_url || stay.photoUrl || ""
  );

  const enrichedStay = useMemo(
    () => ({
      ...stay,
      kind: stay.kind || "stay",
      name: stay.name || stay.title,
      title: stay.title || stay.name,
      photoUrl: photoUrl || stay.photoUrl || stay.photo_url || "",
      photo_url: photoUrl || stay.photo_url || stay.photoUrl || "",
    }),
    [stay, photoUrl]
  );

  return (
    <div
      role="button"
      tabIndex={0}
      className={`sb-stay-card ${isTopPick ? "is-top-pick" : ""}`}
      onClick={() => onSelectDetail?.(enrichedStay)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelectDetail?.(enrichedStay);
        }
      }}
    >
      <div className="sb-stay-thumb">
        {photoUrl ? (
          <img src={photoUrl} alt={enrichedStay.title} loading="lazy" />
        ) : (
          <div className="sb-photo-fallback">
            <HandNote text="stay" tilt={-3} />
          </div>
        )}
      </div>

      <div className="sb-stay-body">
        {isTopPick ? (
          <span className="sb-stay-top-badge">
            Top pick
            <svg
              className="sb-stay-circle-svg"
              viewBox="0 0 110 34"
              fill="none"
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              <path
                d="M12 18 C 8 7, 36 3, 62 4 C 92 5, 106 11, 103 20 C 100 29, 68 32, 34 30 C 14 29, 6 23, 14 14"
                stroke="#FF5364"
                strokeWidth="2"
                strokeLinecap="round"
              />
            </svg>
          </span>
        ) : null}

        <h4 className="sb-stay-title">{enrichedStay.title}</h4>
        <p className="sb-stay-sub">
          {stay.highlight ? (
            <MarkedText text={`==${stay.highlight}==`} stroke="#FFE47A" />
          ) : (
            stay.subtitle || stay.note
          )}
        </p>

        <div className="sb-stay-price-row">
          {stay.estimated_price ? (
            <span className="sb-stay-price">{stay.estimated_price}</span>
          ) : null}
          <span className="sb-spread-pill">
            {stay.trust_level === "HANDOFF" ? "Provider Handoff" : "Estimated"}
          </span>
        </div>
      </div>

      <div className="sb-stay-heart">
        <SaveHeart
          item={enrichedStay}
          saved={saved}
          onToggle={onToggleHeart}
        />
      </div>
    </div>
  );
}

function ItineraryPreviewSpread({ boardItems, dates, onOpenItinerary }) {
  const grouped = useMemo(() => {
    const items = Array.isArray(boardItems) ? boardItems : [];
    const stays = [];
    const daysMap = new Map();
    const favourites = [];

    for (const item of items) {
      if (!item) continue;
      if (item.kind === "stay") {
        stays.push(item);
      } else if (item.day) {
        if (!daysMap.has(item.day)) {
          daysMap.set(item.day, []);
        }
        daysMap.get(item.day).push(item);
      } else {
        favourites.push(item);
      }
    }

    const dayGroups = Array.from(daysMap.entries()).sort(([a], [b]) => {
      const numA = parseInt(String(a).replace(/\D+/g, ""), 10);
      const numB = parseInt(String(b).replace(/\D+/g, ""), 10);
      if (Number.isFinite(numA) && Number.isFinite(numB)) {
        return numA - numB;
      }
      return String(a).localeCompare(String(b));
    });

    return { total: items.length, stays, dayGroups, favourites };
  }, [boardItems]);

  return (
    <section
      className="sb-spread sb-spread-itinerary-preview"
      aria-label="Live Itinerary Preview Stack"
    >
      <div className="sb-spread-kicker">
        <span>06 · Live Itinerary Stack</span>
        <span className="sb-spread-pill">
          {grouped.total} saved
        </span>
      </div>

      <div className="sb-spread-header">
        <h3 className="sb-spread-title">Your board so far</h3>
        {dates ? <HandNote text={dates} color="#FF5364" tilt={2} /> : null}
      </div>

      {grouped.total === 0 ? (
        <div className="sb-preview-empty">
          <HandNote
            text="Tap ♥ on any polaroid or stay"
            color="#4B4742"
            tilt={-2}
          />
          <span style={{ fontSize: "13px", lineHeight: 1.5 }}>
            Every saved place lands straight onto your 2D Itinerary board and
            syncs with Chat.
          </span>
        </div>
      ) : (
        <div className="sb-preview-stack">
          {grouped.stays.length > 0 ? (
            <div className="sb-preview-group">
              <div className="sb-preview-group-head">
                <span>Planned Stays</span>
                <span className="sb-preview-count">{grouped.stays.length}</span>
              </div>
              <div className="sb-preview-items">
                {grouped.stays.map((item, idx) => (
                  <span key={item.id || idx} className="sb-preview-chip">
                    {item.name || item.title}
                  </span>
                ))}
              </div>
            </div>
          ) : null}

          {grouped.dayGroups.map(([dayLabel, dayItems]) => (
            <div key={dayLabel} className="sb-preview-group">
              <div className="sb-preview-group-head">
                <span>{dayLabel}</span>
                <span className="sb-preview-count">{dayItems.length}</span>
              </div>
              <div className="sb-preview-items">
                {dayItems.map((item, idx) => (
                  <span key={item.id || idx} className="sb-preview-chip">
                    {item.name || item.title}
                  </span>
                ))}
              </div>
            </div>
          ))}

          <div className="sb-preview-group">
            <div className="sb-preview-group-head">
              <span>Favourites</span>
              <span className="sb-preview-count">
                {grouped.favourites.length}
              </span>
            </div>
            {grouped.favourites.length > 0 ? (
              <div className="sb-preview-items">
                {grouped.favourites.map((item, idx) => (
                  <span key={item.id || idx} className="sb-preview-chip">
                    {item.name || item.title}
                  </span>
                ))}
              </div>
            ) : (
              <span style={{ fontSize: "12px", color: "#96928b" }}>
                All saved places are organized into days.
              </span>
            )}
          </div>
        </div>
      )}

      <button
        type="button"
        className="sb-btn-primary sb-btn-coral"
        style={{ width: "100%", justifyContent: "center" }}
        onClick={() => onOpenItinerary?.()}
      >
        <span>Open Itinerary Board</span>
        <ArrowRightIcon size={15} />
      </button>
    </section>
  );
}

export default function ExploreView({
  spreads = [],
  exploring = false,
  exploreError = "",
  activeDestination = "",
  dates = "",
  boardItems = [],
  heartedIds,
  generalAnswer = null,
  onDismissGeneralAnswer,
  onExplore,
  onSelectDates,
  onToggleHeart,
  onSelectDetail,
  onOpenItinerary,
  onBuildFullPlan,
  planningTrip = false,
  isSignedIn,
  isAuthenticated,
  ambientWeather,
}) {
  const [query, setQuery] = useState("");
  const [activeDateSpreadKey, setActiveDateSpreadKey] = useState(null);
  const stripRef = useRef(null);
  const prevSpreadCountRef = useRef(0);
  const signedIn = Boolean(isSignedIn ?? isAuthenticated);
  const safeSpreads = useMemo(
    () => (Array.isArray(spreads) ? spreads : []),
    [spreads]
  );

  // Smooth-scroll to newly appended spread when spreads.length grows
  useEffect(() => {
    const prevCount = prevSpreadCountRef.current;
    const nextCount = safeSpreads.length;
    prevSpreadCountRef.current = nextCount;

    if (nextCount > prevCount && nextCount > 1) {
      const targetTurn = nextCount - 1;
      const frame = window.requestAnimationFrame(() => {
        const viewport = stripRef.current;
        if (!viewport) return;
        const targetEl = viewport.querySelector(
          `[data-spread-turn="${targetTurn}"]`
        );
        if (targetEl instanceof HTMLElement) {
          viewport.scrollTo({
            left: Math.max(0, targetEl.offsetLeft - 28),
            behavior: "smooth",
          });
        }
      });
      return () => window.cancelAnimationFrame(frame);
    }
    return undefined;
  }, [safeSpreads.length]);

  const savedLookup = useMemo(() => {
    const ids = new Set();
    const names = new Set();
    if (Array.isArray(boardItems)) {
      for (const item of boardItems) {
        if (item?.id) ids.add(String(item.id));
        const label = (item?.name || item?.title || "").trim().toLowerCase();
        if (label) names.add(label);
      }
    }
    if (heartedIds instanceof Set) {
      for (const id of heartedIds) {
        ids.add(String(id));
      }
    }
    return { ids, names };
  }, [boardItems, heartedIds]);

  const isSaved = useCallback(
    (item) => {
      if (!item) return false;
      if (item.id && savedLookup.ids.has(String(item.id))) return true;
      const label = (item.name || item.title || "").trim().toLowerCase();
      return Boolean(label && savedLookup.names.has(label));
    },
    [savedLookup]
  );

  // Scroll horizontally on vertical wheel inside the moodboard strip
  useEffect(() => {
    const viewport = stripRef.current;
    if (!viewport || safeSpreads.length === 0) return undefined;

    const handleWheel = (event) => {
      if (event.ctrlKey || event.metaKey) return;
      if (Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;

      // Allow inner vertical scroll containers to scroll if they have room
      let node = event.target;
      while (node && node !== viewport) {
        if (node instanceof HTMLElement) {
          const style = window.getComputedStyle(node);
          const canScrollY =
            (style.overflowY === "auto" || style.overflowY === "scroll") &&
            node.scrollHeight > node.clientHeight + 2;
          if (canScrollY) {
            const atTop = node.scrollTop <= 0 && event.deltaY < 0;
            const atBottom =
              node.scrollTop + node.clientHeight >= node.scrollHeight - 2 &&
              event.deltaY > 0;
            if (!atTop && !atBottom) {
              return;
            }
          }
        }
        node = node.parentElement;
      }

      event.preventDefault();
      viewport.scrollLeft += event.deltaY;
    };

    viewport.addEventListener("wheel", handleWheel, { passive: false });
    return () => viewport.removeEventListener("wheel", handleWheel);
  }, [safeSpreads.length]);

  const stepSpread = useCallback((direction) => {
    const viewport = stripRef.current;
    if (!viewport) return;
    const spreadEls = Array.from(viewport.querySelectorAll(".sb-spread"));
    if (spreadEls.length === 0) return;

    const currentLeft = viewport.scrollLeft;
    const threshold = 24;

    if (direction > 0) {
      const next = spreadEls.find((el) => el.offsetLeft > currentLeft + threshold);
      if (next) {
        viewport.scrollTo({ left: next.offsetLeft - 28, behavior: "smooth" });
      }
    } else {
      const prevs = spreadEls.filter(
        (el) => el.offsetLeft < currentLeft - threshold
      );
      const prev = prevs[prevs.length - 1];
      if (prev) {
        viewport.scrollTo({ left: prev.offsetLeft - 28, behavior: "smooth" });
      } else {
        viewport.scrollTo({ left: 0, behavior: "smooth" });
      }
    }
  }, []);

  // Left / Right arrow keys step spread-by-spread
  useEffect(() => {
    if (safeSpreads.length === 0) return undefined;
    const handleKeyDown = (event) => {
      const tag = event.target?.tagName?.toLowerCase();
      if (
        tag === "input" ||
        tag === "textarea" ||
        event.target?.isContentEditable
      ) {
        return;
      }
      if (event.key === "ArrowRight") {
        event.preventDefault();
        stepSpread(1);
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        stepSpread(-1);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [safeSpreads.length, stepSpread]);

  const handleSubmit = async (event) => {
    event.preventDefault();
    const trimmed = query.trim();
    if (!trimmed || exploring) return;
    if (signedIn) {
      setQuery("");
    }
    const ok = await onExplore?.(trimmed);
    if (ok) {
      setQuery("");
    }
  };

  const latestSpread = safeSpreads[safeSpreads.length - 1] || null;
  const followUps = latestSpread?.follow_ups || [];

  // Empty / Home State
  if (safeSpreads.length === 0) {
    return (
      <div className="sb-explore-root">
        <div className="sb-explore-home">
          <div className="sb-ambient-pill">
            <span className="sb-ambient-dot" aria-hidden="true" />
            <span>
              {ambientWeather?.line || "Checking the sky where you are…"}
            </span>
          </div>

          <h1 className="sb-home-headline">
            Where shall we{" "}
            <MarkedText text="==wander?==" stroke="#FFE47A" />
          </h1>

          <p className="sb-home-sub">
            Drop a city, a season, or a half-formed daydream. We&apos;ll lay out a
            tactile scrapbook of corners, maps, dates, and stays you can heart
            straight onto your itinerary.
          </p>

          <form className="sb-prompt-form" onSubmit={handleSubmit}>
            <input
              type="text"
              className="sb-prompt-input"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Kyoto in autumn, Lisbon tiles, or 5 slow days by the sea…"
              aria-label="Explore a destination or mood"
            />
            <button
              type="submit"
              className={`sb-prompt-send ${query.trim() ? "is-ready" : ""}`}
              disabled={exploring || !query.trim()}
              aria-label="Explore destination"
            >
              {exploring ? "…" : <UpArrowIcon />}
            </button>
          </form>

          {exploreError ? (
            <div className="sb-inline-error">{exploreError}</div>
          ) : null}

          <GeneralAnswerPopup
            generalAnswer={generalAnswer}
            onDismiss={onDismissGeneralAnswer}
            onExplore={onExplore}
          />

          {exploring ? (
            <div
              className="sb-spread sb-spread-loading"
              style={{ marginTop: "32px", minHeight: "180px", width: "min(92vw, 480px)" }}
            >
              <HandNote
                text="Pinning polaroids & sketching your route…"
                color="#FF5364"
                tilt={-2}
              />
              <span style={{ fontSize: "13px", color: "#66635e" }}>
                Curating places, map pins, seasons, and stays
              </span>
            </div>
          ) : (
            <div className="sb-starter-section">
              <div className="sb-starter-header">
                <HandNote
                  text="or tear open a starter moodboard"
                  color="#66635e"
                  tilt={-1.5}
                  arrow="down-right"
                />
              </div>

              <div
                className="sb-starter-grid"
                aria-label="Destination starters"
              >
                {EXPLORE_STARTERS.map((starter) => (
                  <button
                    key={starter.id}
                    type="button"
                    className="sb-starter-card"
                    style={{ transform: `rotate(${starter.tilt}deg)` }}
                    disabled={exploring}
                    onClick={() => onExplore?.(starter.query)}
                  >
                    <div
                      className="sb-starter-art"
                      style={{ background: starter.tint }}
                    >
                      <span className="sb-starter-tag">{starter.tag}</span>
                      {starter.art}
                    </div>
                    <h3 className="sb-starter-title">{starter.title}</h3>
                    <p className="sb-starter-sub">{starter.subtitle}</p>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    );
  }

  // Horizontal Moodboard Strip State
  return (
    <div className="sb-explore-root">
      <div className="sb-strip-shell">
        <div className="sb-strip-toolbar">
          <div className="sb-strip-meta">
            <span className="sb-strip-dest">
              {activeDestination || latestSpread?.destination || "Moodboard"}
            </span>
            {dates ? (
              <span className="sb-strip-date-badge">{dates}</span>
            ) : null}
            {ambientWeather?.line ? (
              <span
                className="sb-strip-hint"
                style={{ marginLeft: "4px" }}
              >
                · {ambientWeather.line}
              </span>
            ) : null}
          </div>

          <div className="sb-strip-nav">
            <span className="sb-strip-hint">Scroll or use ← → keys</span>
            <button
              type="button"
              className="sb-nav-circle"
              onClick={() => stepSpread(-1)}
              aria-label="Previous spread"
            >
              <ChevronIcon dir="left" />
            </button>
            <button
              type="button"
              className="sb-nav-circle"
              onClick={() => stepSpread(1)}
              aria-label="Next spread"
            >
              <ChevronIcon dir="right" />
            </button>
          </div>
        </div>

        {exploreError ? (
          <div style={{ padding: "0 28px 8px" }}>
            <div className="sb-inline-error" style={{ marginTop: 0 }}>
              {exploreError}
            </div>
          </div>
        ) : null}

        <div ref={stripRef} className="sb-strip-viewport">
          <div className="sb-strip-track">
            {safeSpreads.map((spread, spreadIndex) => (
              <Fragment key={`${spread.destination || "spread"}-${spreadIndex}`}>
                {/* 1. Hero Cover + Handwritten Prompt Title */}
                <HeroSpread
                  spread={spread}
                  spreadIndex={spreadIndex}
                  onBuildFullPlan={onBuildFullPlan}
                  planningTrip={planningTrip}
                />

                {/* 2. Tilted Polaroid Checklist Spread */}
                {spread.places?.length ? (
                  <section
                    className="sb-spread sb-spread-polaroids"
                    aria-label={`Places in ${spread.destination}`}
                  >
                    <div className="sb-spread-kicker">
                      <span>02 · Polaroid Checklist</span>
                      <span className="sb-spread-pill">
                        Click to inspect · ♥ to save
                      </span>
                    </div>
                    <div className="sb-spread-header">
                      <h3 className="sb-spread-title">
                        Corners worth wandering
                      </h3>
                      <HandNote
                        text="heart your favourites"
                        color="#FF5364"
                        tilt={-2}
                        arrow="down-left"
                      />
                    </div>
                    <div className="sb-polaroid-grid">
                      {spread.places.map((place, pIdx) => (
                        <PolaroidCard
                          key={place.id || `${place.title}-${pIdx}`}
                          place={place}
                          destination={spread.destination}
                          index={pIdx}
                          saved={isSaved(place)}
                          onToggleHeart={onToggleHeart}
                          onSelectDetail={onSelectDetail}
                        />
                      ))}
                    </div>
                  </section>
                ) : null}

                {/* 3. Interactive RouteMapSpread */}
                {spread.map_stops?.length || spread.places?.length ? (
                  <RouteMapSpread
                    destination={spread.destination}
                    stops={spread.map_stops}
                    places={spread.places}
                    onSelectPlace={onSelectDetail}
                  />
                ) : null}

                {/* 4. DatePickerSpread (conditional — not repeated on every spread) */}
                {shouldShowDatePicker(
                  spread,
                  spreadIndex,
                  safeSpreads,
                  dates,
                  activeDateSpreadKey
                ) ? (
                  <DatePickerSpread
                    destination={spread.destination}
                    dateWindows={spread.date_windows}
                    selectedDates={dates}
                    onSelectDates={onSelectDates}
                    onInteract={() =>
                      setActiveDateSpreadKey(
                        `${spread.destination || "spread"}-${spreadIndex}`
                      )
                    }
                  />
                ) : null}

                {/* 5. Stays Spread */}
                {spread.stays?.length ? (
                  <section
                    className="sb-spread sb-spread-stays"
                    aria-label={`Where to stay in ${spread.destination}`}
                  >
                    <div className="sb-spread-kicker">
                      <span>05 · Where to Stay</span>
                      <span className="sb-spread-pill">
                        Honest market estimates
                      </span>
                    </div>
                    <div className="sb-spread-header">
                      <h3 className="sb-spread-title">
                        Editorial stays &amp; hideaways
                      </h3>
                      <HandNote text="circled our pick" color="#FF5364" tilt={2} />
                    </div>
                    <div className="sb-stays-list">
                      {spread.stays.map((stay, sIdx) => {
                        const isTopPick =
                          Boolean(stay.recommended) ||
                          (sIdx === 0 &&
                            !spread.stays.some((s) => Boolean(s.recommended)));
                        return (
                          <StayCard
                            key={stay.id || `${stay.title}-${sIdx}`}
                            stay={stay}
                            destination={spread.destination}
                            isTopPick={isTopPick}
                            saved={isSaved(stay)}
                            onToggleHeart={onToggleHeart}
                            onSelectDetail={onSelectDetail}
                          />
                        );
                      })}
                    </div>
                  </section>
                ) : null}
              </Fragment>
            ))}

            {/* Loading Shimmer Spread when exploring further */}
            {exploring ? (
              <section className="sb-spread sb-spread-loading">
                <HandNote
                  text="Adding new spreads…"
                  color="#FF5364"
                  tilt={-2}
                />
                <span style={{ fontSize: "13px", color: "#66635e" }}>
                  Fetching photos, map stops, and stays
                </span>
              </section>
            ) : null}

            {/* 6. Live-Synced Itinerary Preview Stack */}
            <ItineraryPreviewSpread
              boardItems={boardItems}
              dates={dates}
              onOpenItinerary={onOpenItinerary}
            />
          </div>
        </div>

        {/* Floating General Answer Popup */}
        <GeneralAnswerPopup
          generalAnswer={generalAnswer}
          onDismiss={onDismissGeneralAnswer}
          onExplore={onExplore}
        />

        {/* Floating Bottom Prompt Bar + Follow-up Chips */}
        <div className="sb-bottom-dock">
          {followUps.length > 0 ? (
            <div className="sb-followup-row">
              {followUps.slice(0, 4).map((chip) => (
                <button
                  key={chip}
                  type="button"
                  className="sb-followup-chip"
                  disabled={exploring}
                  onClick={() => onExplore?.(chip)}
                >
                  {chip}
                </button>
              ))}
            </div>
          ) : null}

          <form className="sb-prompt-form" onSubmit={handleSubmit}>
            <input
              type="text"
              className="sb-prompt-input"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={`Explore more in ${
                activeDestination || latestSpread?.destination || "this trip"
              } or ask for a new vibe…`}
              aria-label="Explore further"
            />
            <button
              type="submit"
              className={`sb-prompt-send ${query.trim() ? "is-ready" : ""}`}
              disabled={exploring || !query.trim()}
              aria-label="Send explore prompt"
            >
              {exploring ? "…" : <UpArrowIcon />}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
