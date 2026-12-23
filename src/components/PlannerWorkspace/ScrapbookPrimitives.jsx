import { Fragment, useEffect, useRef, useState } from "react";
import "./scrapbook.css";

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000"
)
  .trim()
  .replace(/\/+$/, "");

const photoPromiseCache = new Map();
const photoResolvedCache = new Map();

/**
 * Fetches a curated photo URL from `/api/planner/photo` with a module-level
 * promise & result cache. Returns `initialUrl` immediately when provided.
 */
export function usePhoto(subject, kind = "named", initialUrl = "") {
  const cleanInitial =
    typeof initialUrl === "string" && /^https?:\/\//i.test(initialUrl.trim())
      ? initialUrl.trim()
      : "";
  const cleanSubject = typeof subject === "string" ? subject.trim() : "";
  const cacheKey = cleanSubject ? `${kind}::${cleanSubject.toLowerCase()}` : "";

  const [url, setUrl] = useState(() => {
    if (cleanInitial) return cleanInitial;
    if (cacheKey && photoResolvedCache.has(cacheKey)) {
      return photoResolvedCache.get(cacheKey);
    }
    return null;
  });

  useEffect(() => {
    if (cleanInitial) {
      setUrl(cleanInitial);
      return undefined;
    }
    if (!cacheKey) {
      setUrl(null);
      return undefined;
    }
    if (photoResolvedCache.has(cacheKey)) {
      setUrl(photoResolvedCache.get(cacheKey));
      return undefined;
    }

    let cancelled = false;
    let promise = photoPromiseCache.get(cacheKey);
    if (!promise) {
      const endpoint = `${API_BASE_URL}/api/planner/photo?q=${encodeURIComponent(
        cleanSubject
      )}&kind=${encodeURIComponent(kind)}`;
      promise = fetch(endpoint)
        .then(async (res) => {
          if (!res.ok) return null;
          const payload = await res.json();
          const data = payload?.data ?? payload;
          const resolved =
            typeof data?.url === "string" && /^https?:\/\//i.test(data.url)
              ? data.url
              : null;
          photoResolvedCache.set(cacheKey, resolved);
          return resolved;
        })
        .catch(() => {
          photoResolvedCache.set(cacheKey, null);
          return null;
        });
      photoPromiseCache.set(cacheKey, promise);
    }

    promise.then((resolved) => {
      if (!cancelled) {
        setUrl(resolved);
      }
    });

    return () => {
      cancelled = true;
    };
  }, [cacheKey, cleanInitial, cleanSubject, kind]);

  return url;
}

/**
 * Renders text with optional `==highlighted==` amber highlighter strokes
 * and `~underlined~` hand-drawn wavy underlines.
 */
export function MarkedText({ text, stroke = "#FFE47A", className = "" }) {
  if (!text || typeof text !== "string") return null;

  const pattern = /(==[^=]+==|~[^~]+~)/g;
  const parts = text.split(pattern);

  return (
    <span className={`sb-marked-text ${className}`.trim()}>
      {parts.map((part, idx) => {
        if (!part) return null;

        if (part.startsWith("==") && part.endsWith("==") && part.length > 4) {
          const inner = part.slice(2, -2);
          return (
            <span key={idx} className="sb-mark-highlight">
              <svg
                className="sb-mark-highlight-svg"
                viewBox="0 0 120 26"
                preserveAspectRatio="none"
                aria-hidden="true"
              >
                <path
                  d="M2 18 C 28 13, 62 12, 118 15 L 116 23 C 74 21, 32 22, 4 24 Z"
                  fill={stroke}
                />
                <path
                  d="M4 11 C 34 8, 78 9, 117 11 L 118 18 C 72 16, 32 17, 3 19 Z"
                  fill={stroke}
                  opacity="0.72"
                />
              </svg>
              <span className="sb-mark-inner">{inner}</span>
            </span>
          );
        }

        if (part.startsWith("~") && part.endsWith("~") && part.length > 2) {
          const inner = part.slice(1, -1);
          return (
            <span key={idx} className="sb-mark-underline">
              <span className="sb-mark-inner">{inner}</span>
              <svg
                className="sb-mark-underline-svg"
                viewBox="0 0 120 10"
                preserveAspectRatio="none"
                aria-hidden="true"
              >
                <path
                  d="M2 6 Q 24 2, 46 6 T 90 5 T 118 6"
                  fill="none"
                  stroke={stroke === "#FFE47A" ? "#FEB600" : stroke}
                  strokeWidth="2.4"
                  strokeLinecap="round"
                />
              </svg>
            </span>
          );
        }

        return <Fragment key={idx}>{part}</Fragment>;
      })}
    </span>
  );
}

const ARROW_PATHS = {
  right: {
    viewBox: "0 0 42 22",
    path: "M3 14 C 14 16, 26 12, 36 7 M 30 4 L 38 6 L 34 14",
  },
  left: {
    viewBox: "0 0 42 22",
    path: "M39 14 C 28 16, 16 12, 6 7 M 12 4 L 4 6 L 8 14",
  },
  down: {
    viewBox: "0 0 26 36",
    path: "M13 3 C 17 12, 15 22, 11 31 M 6 25 L 11 33 L 18 27",
  },
  up: {
    viewBox: "0 0 26 36",
    path: "M13 33 C 9 24, 11 14, 15 5 M 8 10 L 15 3 L 20 11",
  },
  "down-left": {
    viewBox: "0 0 36 32",
    path: "M32 4 C 24 14, 16 20, 7 25 M 14 27 L 5 26 L 9 18",
  },
  "down-right": {
    viewBox: "0 0 36 32",
    path: "M4 4 C 12 14, 20 20, 29 25 M 22 27 L 31 26 L 27 18",
  },
};

/**
 * Handwritten margin note in Caveat with optional tilt and curved SVG arrow.
 */
export function HandNote({
  text,
  color = "#4B4742",
  tilt = -2,
  arrow = false,
  className = "",
}) {
  if (!text) return null;

  const arrowKey =
    typeof arrow === "string" && ARROW_PATHS[arrow]
      ? arrow
      : arrow
      ? "down-right"
      : null;
  const arrowDef = arrowKey ? ARROW_PATHS[arrowKey] : null;
  const numericTilt = typeof tilt === "number" ? tilt : -2;

  return (
    <span
      className={`sb-hand-note ${arrowKey ? `sb-hand-note--${arrowKey}` : ""} ${className}`.trim()}
      style={{
        color,
        transform: `rotate(${numericTilt}deg)`,
      }}
    >
      {arrowKey === "left" || arrowKey === "up" ? (
        <svg
          className="sb-hand-arrow"
          viewBox={arrowDef.viewBox}
          fill="none"
          aria-hidden="true"
        >
          <path
            d={arrowDef.path}
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      ) : null}
      <span className="sb-hand-note-text">{text}</span>
      {arrowDef && arrowKey !== "left" && arrowKey !== "up" ? (
        <svg
          className="sb-hand-arrow"
          viewBox={arrowDef.viewBox}
          fill="none"
          aria-hidden="true"
        >
          <path
            d={arrowDef.path}
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      ) : null}
    </span>
  );
}

/**
 * Heart button for saving/removing items; dispatches `planner:save-flight`
 * so `SavedIsland` can animate a flying thumbnail to `[data-nav-tab="itinerary"]`.
 */
export function SaveHeart({ item, saved = false, onToggle, className = "" }) {
  const btnRef = useRef(null);
  const labelName = item?.name || item?.title || "this place";

  const handleClick = (event) => {
    event.stopPropagation();
    event.preventDefault();

    const action = saved ? "removed" : "added";
    const rect = btnRef.current?.getBoundingClientRect();
    const fromRect = rect
      ? {
          left: rect.left,
          top: rect.top,
          width: rect.width,
          height: rect.height,
        }
      : null;

    if (typeof window !== "undefined") {
      window.dispatchEvent(
        new CustomEvent("planner:save-flight", {
          detail: {
            fromRect,
            photo: item?.photoUrl || item?.photo_url || item?.photo || "",
            name: labelName,
            action,
          },
        })
      );
    }

    onToggle?.(item);
  };

  return (
    <button
      ref={btnRef}
      type="button"
      className={`sb-save-heart ${saved ? "is-saved" : ""} ${className}`.trim()}
      onClick={handleClick}
      aria-pressed={saved}
      aria-label={
        saved
          ? `Remove ${labelName} from itinerary`
          : `Save ${labelName} to itinerary`
      }
      title={saved ? "Saved to itinerary" : "Save to itinerary"}
    >
      <svg
        width="16"
        height="16"
        viewBox="0 0 24 24"
        fill={saved ? "currentColor" : "none"}
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z" />
      </svg>
    </button>
  );
}

/**
 * Workspace-level overlay that listens to `planner:save-flight`, arcs a mini
 * polaroid thumbnail toward `[data-nav-tab="itinerary"]`, and displays a clean
 * floating toast pill.
 */
export function SavedIsland() {
  const [toast, setToast] = useState(null);
  const [flights, setFlights] = useState([]);
  const toastTimerRef = useRef(null);

  useEffect(() => {
    const handleFlight = (event) => {
      const detail = event?.detail || {};
      const action = detail.action === "removed" ? "removed" : "added";
      const name = detail.name || "Place";
      const photo = detail.photo || "";
      const fromRect = detail.fromRect || null;

      if (toastTimerRef.current) {
        window.clearTimeout(toastTimerRef.current);
      }
      setToast({
        id: Date.now(),
        action,
        name,
        photo,
      });
      toastTimerRef.current = window.setTimeout(() => {
        setToast(null);
      }, 2400);

      if (action === "added" && fromRect) {
        const targetEl = document.querySelector('[data-nav-tab="itinerary"]');
        if (targetEl) {
          const targetRect = targetEl.getBoundingClientRect();
          const flightId = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
          setFlights((prev) => [
            ...prev,
            {
              id: flightId,
              photo,
              name,
              startX: fromRect.left + fromRect.width / 2,
              startY: fromRect.top + fromRect.height / 2,
              endX: targetRect.left + targetRect.width / 2,
              endY: targetRect.top + targetRect.height / 2,
            },
          ]);
        }
      }
    };

    window.addEventListener("planner:save-flight", handleFlight);
    return () => {
      window.removeEventListener("planner:save-flight", handleFlight);
      if (toastTimerRef.current) {
        window.clearTimeout(toastTimerRef.current);
      }
    };
  }, []);

  const handleFlightDone = (flightId) => {
    setFlights((prev) => prev.filter((item) => item.id !== flightId));
  };

  return (
    <div className="sb-saved-island-layer" aria-live="polite">
      {flights.map((flight) => (
        <FlyingThumbnail
          key={flight.id}
          flight={flight}
          onComplete={() => handleFlightDone(flight.id)}
        />
      ))}

      {toast ? (
        <div
          key={toast.id}
          className={`sb-saved-toast ${
            toast.action === "removed" ? "is-removed" : "is-added"
          }`}
          role="status"
        >
          <span className="sb-saved-toast-dot" aria-hidden="true">
            {toast.action === "removed" ? "♡" : "♥"}
          </span>
          <span className="sb-saved-toast-label">
            {toast.action === "removed"
              ? "Removed from itinerary"
              : "Saved to itinerary"}
          </span>
          {toast.name ? (
            <span className="sb-saved-toast-name">· {toast.name}</span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function FlyingThumbnail({ flight, onComplete }) {
  const elRef = useRef(null);

  useEffect(() => {
    const el = elRef.current;
    if (!el || typeof el.animate !== "function") {
      const fallback = window.setTimeout(onComplete, 400);
      return () => window.clearTimeout(fallback);
    }

    const dx = flight.endX - flight.startX;
    const dy = flight.endY - flight.startY;
    const midX = dx * 0.48;
    const midY = Math.min(dy * 0.45, -72) - 44;

    const anim = el.animate(
      [
        {
          transform: "translate(-50%, -50%) translate(0px, 0px) scale(0.9) rotate(-6deg)",
          opacity: 1,
        },
        {
          transform: `translate(-50%, -50%) translate(${midX}px, ${midY}px) scale(1.06) rotate(7deg)`,
          opacity: 0.98,
          offset: 0.52,
        },
        {
          transform: `translate(-50%, -50%) translate(${dx}px, ${dy}px) scale(0.32) rotate(14deg)`,
          opacity: 0,
        },
      ],
      {
        duration: 620,
        easing: "cubic-bezier(0.22, 1, 0.36, 1)",
        fill: "forwards",
      }
    );

    anim.onfinish = () => {
      onComplete();
    };
    return () => {
      anim.cancel();
    };
  }, [flight, onComplete]);

  return (
    <div
      ref={elRef}
      className="sb-flying-thumb"
      style={{
        left: `${flight.startX}px`,
        top: `${flight.startY}px`,
      }}
      aria-hidden="true"
    >
      {flight.photo ? (
        <img src={flight.photo} alt="" />
      ) : (
        <span className="sb-flying-thumb-fallback">♥</span>
      )}
    </div>
  );
}

function inferProcessingVariant(label = "", variant = "auto") {
  if (variant && variant !== "auto") return variant;
  const low = String(label || "").toLowerCase();
  if (/\b(?:train|rail|bus|car|road|ground|transit|driving)\b/.test(low)) {
    return "train";
  }
  if (/\b(?:flight|air|fly|fare|airline|duffel)\b/.test(low)) {
    return "flight";
  }
  if (/\b(?:stay|hotel|hostel|room|accommodation|trivago)\b/.test(low)) {
    return "stay";
  }
  if (/\b(?:reshap|rearrang|board|draft|itinerary|validat|updat|edit|plan)\b/.test(low)) {
    return "pen";
  }
  return "compass";
}

function ProcessingIcon({ variant }) {
  if (variant === "train") {
    return (
      <span className="sb-proc-track sb-proc-train" aria-hidden="true">
        <span className="sb-proc-rail" />
        <svg className="sb-proc-mover" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
          <rect x="5" y="4" width="14" height="13" rx="3" />
          <path d="M5 11h14" />
          <circle cx="9" cy="14" r="1" fill="currentColor" stroke="none" />
          <circle cx="15" cy="14" r="1" fill="currentColor" stroke="none" />
          <path d="M8 17l-2 3M16 17l2 3" />
        </svg>
      </span>
    );
  }
  if (variant === "flight") {
    return (
      <span className="sb-proc-track sb-proc-flight" aria-hidden="true">
        <span className="sb-proc-rail sb-proc-rail-arc" />
        <svg className="sb-proc-mover" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
          <path d="M22 2L11 13" />
          <path d="M22 2L15 22l-4-9-9-4 20-7z" />
        </svg>
      </span>
    );
  }
  if (variant === "stay") {
    return (
      <span className="sb-proc-track sb-proc-stay" aria-hidden="true">
        <svg className="sb-proc-bob" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 11l9-7 9 7" />
          <path d="M5 10v10h14V10" />
          <path d="M9 20v-6h6v6" />
        </svg>
      </span>
    );
  }
  if (variant === "pen") {
    return (
      <span className="sb-proc-track sb-proc-pen" aria-hidden="true">
        <svg className="sb-proc-tilt" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 19l7-7 3 3-7 7-3-3z" />
          <path d="M18 13l-1.5-7.5L2 2l3.5 14.5L13 18l5-5z" />
          <path d="M2 2l7.586 7.586" />
        </svg>
      </span>
    );
  }
  return (
    <span className="sb-proc-track sb-proc-compass" aria-hidden="true">
      <svg className="sb-proc-spin" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
        <circle cx="12" cy="12" r="9" />
        <polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76" fill="currentColor" stroke="none" opacity="0.22" />
        <polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76" />
      </svg>
    </span>
  );
}

/**
 * Lighter inline animated icon pill for pending / processing stages across
 * Chat, Explore, Itinerary, and Bookings.
 */
export function ProcessingPill({
  label = "Working on it…",
  variant = "auto",
  className = "",
}) {
  const resolvedVariant = inferProcessingVariant(label, variant);
  return (
    <div
      className={`sb-processing-pill is-${resolvedVariant} ${className}`.trim()}
      role="status"
      aria-live="polite"
    >
      <ProcessingIcon variant={resolvedVariant} />
      <span className="sb-processing-label">{label}</span>
      <span className="sb-pill-dots" aria-hidden="true">
        <span />
        <span />
        <span />
      </span>
    </div>
  );
}
