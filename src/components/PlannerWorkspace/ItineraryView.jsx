import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { HandNote, SaveHeart, usePhoto } from "./ScrapbookPrimitives.jsx";
import AskPanel, { PLANNER_ITEM_MIME } from "./AskPanel.jsx";
import { arrangeBoard, getNextDayLabel } from "./boardArrange.js";
import { Camera } from "./boardCamera.js";
import "./board.css";

const BOARD_CARD_MIME = "application/x-board-card-id";

const STARTER_CHIPS = [
  "Group by day",
  "Add a dinner spot",
  "Slow down Day 2",
  "Where should I get coffee?",
];

const RESHAPE_VERBS_RE =
  /\b(group|plan|move|swap|remove|day|add|reorder|slow|pack|schedule|note|organize|rearrange|split|merge|lighten|tighten|make)\b/i;

const ASK_INTENT_RE =
  /(\?|\b(what|where|best|recommend|how|why|food|eat|coffee|cafes?|restaurants?|bars?|drinks?|tips?|hidden|neighborhoods?|areas?|tell me|suggest)\b)/i;

const EXPLICIT_MUTATION_START_RE =
  /^\s*(group|plan|move|swap|remove|add|reorder|slow|pack|schedule|organize|rearrange|make|put|split|merge)\b/i;

function routeBoardPrompt(prompt) {
  const trimmed = String(prompt || "").trim();
  if (!trimmed) return "agent";
  if (EXPLICIT_MUTATION_START_RE.test(trimmed) && !trimmed.endsWith("?")) {
    return "agent";
  }
  if (ASK_INTENT_RE.test(trimmed)) {
    // Only route to agent if it's clearly a direct board edit without a question mark
    if (!trimmed.endsWith("?") && RESHAPE_VERBS_RE.test(trimmed) && /\b(day\s*\d|board|plan|itinerary|schedule)\b/i.test(trimmed)) {
      return "agent";
    }
    return "ask";
  }
  if (RESHAPE_VERBS_RE.test(trimmed)) {
    return "agent";
  }
  return "ask";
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

function BoardPolaroidCard({
  rect,
  activeDestination,
  busy,
  isDragging,
  isCardDropTarget,
  onDragStart,
  onDragEnd,
  onCardDragOver,
  onCardDragLeave,
  onCardDrop,
  onToggleHeart,
  onSelectDetail,
}) {
  const item = rect.item;
  const title = item.name || item.title || "Untitled place";
  const subject = item.subject || (activeDestination ? `${title} ${activeDestination}` : title);
  const initialUrl = item.photoUrl || item.photo_url || item.image || "";
  const resolvedPhoto = usePhoto(subject, "named", initialUrl);

  const timeLabel = item.time ? String(item.time).trim() : "";
  const timeKey = timeLabel.toLowerCase();
  const metaLeft = item.neighborhood || item.place || "";
  const metaRight = item.price || "";

  const detailItem = {
    ...item,
    name: title,
    title,
    photoUrl: resolvedPhoto || initialUrl,
  };

  return (
    <article
      className={`itn-card ${busy ? "is-busy" : ""} ${isDragging ? "is-dragging" : ""} ${
        isCardDropTarget ? "is-card-drop-target" : ""
      }`}
      data-board-card="true"
      draggable="true"
      onDragStart={(event) => onDragStart(event, item)}
      onDragEnd={onDragEnd}
      onDragOver={(event) => onCardDragOver(event, item, rect.sectionId)}
      onDragLeave={onCardDragLeave}
      onDrop={(event) => onCardDrop(event, item, rect)}
      onClick={() => onSelectDetail?.(detailItem)}
      style={{
        left: `${rect.x}px`,
        top: `${rect.y}px`,
        width: `${rect.w}px`,
        height: `${rect.h}px`,
        transform: `rotate(${rect.tilt}deg)`,
      }}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onSelectDetail?.(detailItem);
        }
      }}
    >
      <div className="itn-card-photo-wrap">
        {resolvedPhoto ? (
          <img
            src={resolvedPhoto}
            alt={title}
            className="itn-card-photo"
            loading="lazy"
          />
        ) : (
          <div className="itn-card-photo-placeholder" aria-hidden="true">
            {title.slice(0, 1).toUpperCase()}
          </div>
        )}

        <div className="itn-card-badges">
          {timeLabel ? (
            <span className="itn-time-badge" data-time={timeKey}>
              {timeLabel}
            </span>
          ) : null}
          {item.recommended ? (
            <span className="itn-rec-badge">Top stay</span>
          ) : null}
        </div>

        <div className="itn-card-heart">
          <SaveHeart
            item={detailItem}
            saved={true}
            onToggle={() => onToggleHeart?.(detailItem)}
          />
        </div>
      </div>

      <div className="itn-card-body">
        <h3 className="itn-card-title">{title}</h3>
        {metaLeft || metaRight ? (
          <div className="itn-card-meta">
            <span>{metaLeft}</span>
            {metaRight ? <span>{metaRight}</span> : null}
          </div>
        ) : null}
        {item.note ? (
          <div className="itn-card-note">
            <HandNote
              text={item.note}
              tilt={rect.tilt > 0 ? -1.4 : 1.2}
              arrow="right"
              color="#554F47"
            />
          </div>
        ) : null}
      </div>
    </article>
  );
}

export default function ItineraryView({
  items = [],
  activeDestination = "",
  dates = "",
  explorePrompts = [],
  onUpdateItems,
  onToggleHeart,
  onSelectDetail,
  onRunBoardAgent,
  onAskBoard,
  onOpenExplore,
  onOpenBookings,
  isSignedIn = false,
  busy = false,
  error = null,
}) {
  const viewportRef = useRef(null);
  const worldRef = useRef(null);
  const cameraRef = useRef(null);
  const hasFittedRef = useRef(false);
  const prevSectionCountRef = useRef(0);

  const [zoomPct, setZoomPct] = useState(100);
  const [promptInput, setPromptInput] = useState("");
  const [draggingCardId, setDraggingCardId] = useState(null);
  const [externalDragging, setExternalDragging] = useState(false);
  const [dropSectionId, setDropSectionId] = useState(null);
  const [dropTargetCardId, setDropTargetCardId] = useState(null);

  const [askOpen, setAskOpen] = useState(false);
  const [askBusy, setAskBusy] = useState(false);
  const [askState, setAskState] = useState(null);

  const safeItems = useMemo(() => (Array.isArray(items) ? items : []), [items]);
  const layout = useMemo(() => arrangeBoard(safeItems), [safeItems]);
  const nextDayLabel = useMemo(() => getNextDayLabel(safeItems), [safeItems]);

  const savedNames = useMemo(() => {
    const set = new Set();
    for (const item of safeItems) {
      const key = (item?.name || item?.title || "").trim().toLowerCase();
      if (key) set.add(key);
    }
    return set;
  }, [safeItems]);

  const isAnyDragging = Boolean(draggingCardId || externalDragging);
  const hasItems = safeItems.length > 0;

  // Initialize 2D pan/zoom camera
  useEffect(() => {
    const viewport = viewportRef.current;
    const world = worldRef.current;
    if (!viewport || !world || !hasItems) return undefined;

    const cam = new Camera(viewport, world, {
      minZoom: 0.28,
      maxZoom: 2.2,
      onZoomChange: (z) => setZoomPct(Math.round(z * 100)),
    });
    cameraRef.current = cam;
    hasFittedRef.current = false;

    return () => {
      cam.destroy();
      cameraRef.current = null;
    };
  }, [hasItems]);

  // Fit board on initial load or when column structure changes significantly
  useEffect(() => {
    const cam = cameraRef.current;
    if (!cam || safeItems.length === 0) return;

    const sectionCount = layout.sections.length;
    if (!hasFittedRef.current) {
      hasFittedRef.current = true;
      prevSectionCountRef.current = sectionCount;
      cam.fit(layout.bounds, { x: 64, top: 84, bottom: 130 }, true);
    } else if (sectionCount !== prevSectionCountRef.current) {
      prevSectionCountRef.current = sectionCount;
      cam.fit(layout.bounds, { x: 64, top: 84, bottom: 130 }, false);
    }
  }, [layout.bounds, layout.sections.length, safeItems.length]);

  const handleFit = useCallback(() => {
    cameraRef.current?.fit(layout.bounds, { x: 64, top: 84, bottom: 130 }, false);
  }, [layout.bounds]);

  const handleZoomIn = useCallback(() => {
    cameraRef.current?.zoomBy(1.22);
  }, []);

  const handleZoomOut = useCallback(() => {
    cameraRef.current?.zoomBy(1 / 1.22);
  }, []);

  const handleZoomReset = useCallback(() => {
    cameraRef.current?.reset();
  }, []);

  // Drag-and-drop helpers
  const clearDragState = useCallback(() => {
    setDraggingCardId(null);
    setExternalDragging(false);
    setDropSectionId(null);
    setDropTargetCardId(null);
  }, []);

  const handleCardDragStart = useCallback((event, item) => {
    event.stopPropagation();
    setDraggingCardId(item.id);
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData(BOARD_CARD_MIME, String(item.id));
    event.dataTransfer.setData("text/plain", item.name || item.title || "");
  }, []);

  const applyDrop = useCallback(
    (event, targetKind, targetDay, beforeItemId = null) => {
      event.preventDefault();
      event.stopPropagation();

      const externalPayload = event.dataTransfer.getData(PLANNER_ITEM_MIME);
      const draggedId =
        event.dataTransfer.getData(BOARD_CARD_MIME) || draggingCardId;

      clearDragState();

      if (!onUpdateItems) return;

      const resolvedDay = targetKind === "day" ? targetDay : null;
      const resolvedKind =
        targetKind === "stays"
          ? "stay"
          : targetKind === "favourites"
            ? "place"
            : null;

      // Case 1: Dropped from AskPanel (new item)
      if (externalPayload) {
        try {
          const parsed = JSON.parse(externalPayload);
          const name = parsed.name || parsed.title || "Saved place";
          const newItem = {
            ...parsed,
            id:
              parsed.id && !safeItems.some((it) => it.id === parsed.id)
                ? parsed.id
                : `board-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
            name,
            title: name,
            kind: resolvedKind || parsed.kind || "place",
            day: resolvedDay,
            addedAt: Date.now(),
          };

          const nextItems = [...safeItems];
          if (beforeItemId) {
            const idx = nextItems.findIndex((it) => it.id === beforeItemId);
            if (idx >= 0) {
              nextItems.splice(idx, 0, newItem);
            } else {
              nextItems.push(newItem);
            }
          } else {
            nextItems.push(newItem);
          }
          onUpdateItems(nextItems);
          return;
        } catch {
          // Malformed payload; ignore
        }
      }

      // Case 2: Reordering / moving existing board card
      if (!draggedId) return;
      const sourceIndex = safeItems.findIndex((it) => String(it.id) === String(draggedId));
      if (sourceIndex === -1) return;

      const sourceItem = safeItems[sourceIndex];
      const updatedItem = {
        ...sourceItem,
        day: resolvedDay,
        kind:
          resolvedKind ||
          (targetKind === "day" ? sourceItem.kind || "place" : sourceItem.kind),
      };

      const withoutSource = safeItems.filter((_, idx) => idx !== sourceIndex);
      if (beforeItemId && String(beforeItemId) !== String(draggedId)) {
        const targetIdx = withoutSource.findIndex(
          (it) => String(it.id) === String(beforeItemId)
        );
        if (targetIdx >= 0) {
          withoutSource.splice(targetIdx, 0, updatedItem);
          onUpdateItems(withoutSource);
          return;
        }
      }

      withoutSource.push(updatedItem);
      onUpdateItems(withoutSource);
    },
    [clearDragState, draggingCardId, onUpdateItems, safeItems]
  );

  const handleSectionDragOver = useCallback((event, sectionId) => {
    event.preventDefault();
    const isExternal = Array.from(event.dataTransfer.types || []).includes(
      PLANNER_ITEM_MIME
    );
    event.dataTransfer.dropEffect = isExternal ? "copy" : "move";
    setDropSectionId(sectionId);
  }, []);

  const handleCardDragOver = useCallback((event, item, sectionId) => {
    event.preventDefault();
    event.stopPropagation();
    const isExternal = Array.from(event.dataTransfer.types || []).includes(
      PLANNER_ITEM_MIME
    );
    event.dataTransfer.dropEffect = isExternal ? "copy" : "move";
    setDropSectionId(sectionId);
    setDropTargetCardId(item.id);
  }, []);

  const handleCardDragLeave = useCallback(() => {
    setDropTargetCardId(null);
  }, []);

  // Prompt submission & intent routing
  const runPrompt = useCallback(
    async (rawText) => {
      const prompt = String(rawText || "").trim();
      if (!prompt) return;

      const intent = routeBoardPrompt(prompt);

      if (intent === "ask" && typeof onAskBoard === "function") {
        setAskOpen(true);
        setAskBusy(true);
        setAskState({ question: prompt, answer: "", places: [], error: "" });
        try {
          const result = await onAskBoard(prompt);
          if (!result) {
            // Likely gated by sign-in modal
            setAskOpen(false);
            setAskBusy(false);
            return;
          }
          const payload = result?.data ?? result;
          setAskState({
            question: prompt,
            answer: payload?.answer || "",
            places: Array.isArray(payload?.places) ? payload.places : [],
            error: payload?.error || "",
          });
        } catch (err) {
          setAskState({
            question: prompt,
            answer: "",
            places: [],
            error: err?.message || "Could not get an answer right now.",
          });
        } finally {
          setAskBusy(false);
        }
        return;
      }

      if (typeof onRunBoardAgent === "function") {
        await onRunBoardAgent(prompt);
      }
    },
    [onAskBoard, onRunBoardAgent]
  );

  const handleFormSubmit = async (event) => {
    event.preventDefault();
    const trimmed = promptInput.trim();
    if (!trimmed || busy || askBusy) return;
    if (isSignedIn) {
      setPromptInput("");
    }
    await runPrompt(trimmed);
    if (!isSignedIn) {
      setPromptInput("");
    }
  };

  const handleMakeAPlan = useCallback(() => {
    if (busy || typeof onRunBoardAgent !== "function") return;
    onRunBoardAgent(
      "Make these favourites into a day-by-day plan with morning, afternoon, and evening pacing and short handwritten notes."
    );
  }, [busy, onRunBoardAgent]);

  const starterChips = useMemo(() => {
    if (Array.isArray(explorePrompts) && explorePrompts.length > 0 && activeDestination) {
      return [
        "Group by day",
        `Add a dinner spot in ${activeDestination}`,
        "Slow down Day 2",
        "Where should I get coffee?",
      ];
    }
    return STARTER_CHIPS;
  }, [activeDestination, explorePrompts]);

  // Empty state
  if (safeItems.length === 0) {
    return (
      <section className="itn-empty" aria-label="Empty itinerary moodboard">
        <div className="itn-topbar">
          <div className="itn-title-pill">
            <span className="itn-title-name">
              {activeDestination || "Itinerary Board"}
            </span>
            {dates ? (
              <>
                <span className="itn-title-sep">·</span>
                <span className="itn-title-meta">{dates}</span>
              </>
            ) : null}
          </div>
          {onOpenBookings ? (
            <div className="itn-topbar-actions">
              <button
                type="button"
                className="itn-bookings-pill"
                onClick={onOpenBookings}
              >
                <span>Bookings &amp; Budget</span>
                <span aria-hidden="true">→</span>
              </button>
            </div>
          ) : null}
        </div>

        <div className="itn-empty-card">
          <div className="itn-empty-eyebrow">Pin places as you wander</div>
          <h1 className="itn-empty-title">Your travel moodboard</h1>
          <p className="itn-empty-copy">
            Heart any landmark, cafe, or boutique stay in Explore — or ask in Chat —
            and it lands here as a polaroid ready to arrange into days.
          </p>
          <div className="itn-empty-actions">
            <button
              type="button"
              className="itn-primary-btn"
              onClick={onOpenExplore}
            >
              <span>Heart places in Explore</span>
              <span aria-hidden="true">→</span>
            </button>
            {onOpenBookings ? (
              <button
                type="button"
                className="itn-secondary-btn"
                onClick={onOpenBookings}
              >
                <span>Bookings &amp; Budget</span>
              </button>
            ) : null}
          </div>
        </div>
      </section>
    );
  }

  const newDayX =
    layout.sections.length > 0
      ? layout.sections[layout.sections.length - 1].x +
        layout.sections[layout.sections.length - 1].w +
        72
      : 56;

  return (
    <section
      ref={viewportRef}
      className="itn-viewport"
      aria-label="Itinerary moodboard canvas"
    >
      {/* Top-left board title & Bookings jump pill */}
      <div className="itn-topbar" data-board-ui="true">
        <div className="itn-title-pill">
          <span className="itn-title-name">
            {activeDestination || "Trip Moodboard"}
          </span>
          {dates ? (
            <>
              <span className="itn-title-sep">·</span>
              <span className="itn-title-meta">{dates}</span>
            </>
          ) : null}
          <span className="itn-title-sep">·</span>
          <span className="itn-title-meta">
            {safeItems.length} {safeItems.length === 1 ? "place" : "places"}
          </span>
        </div>

        <div className="itn-topbar-actions">
          {onOpenBookings ? (
            <button
              type="button"
              className="itn-bookings-pill"
              onClick={onOpenBookings}
            >
              <span>Bookings &amp; Budget</span>
              <span aria-hidden="true">→</span>
            </button>
          ) : null}
        </div>
      </div>

      {busy ? (
        <div className="itn-busy-pill" data-board-ui="true" role="status">
          <span className="pl-ask-dots" aria-hidden="true">
            <span />
            <span />
            <span />
          </span>
          <span>Reshaping your board…</span>
        </div>
      ) : null}

      {error ? (
        <div className="itn-error-banner" data-board-ui="true" role="alert">
          {error}
        </div>
      ) : null}

      {/* 2D Infinite World */}
      <div ref={worldRef} className="itn-world">
        {/* Section columns (drop zones + headers) */}
        {layout.sections.map((section) => (
          <div
            key={section.id}
            className={`itn-section ${
              dropSectionId === section.id ? "is-drop-target" : ""
            }`}
            style={{
              left: `${section.x - 12}px`,
              top: `${section.y - 10}px`,
              width: `${section.w + 24}px`,
              height: `${section.h + 24}px`,
              padding: "10px 12px",
            }}
            onDragOver={(event) => handleSectionDragOver(event, section.id)}
            onDragLeave={() => {
              setDropSectionId((curr) => (curr === section.id ? null : curr));
            }}
            onDrop={(event) => applyDrop(event, section.kind, section.day)}
          >
            <div className="itn-section-head">
              <h2 className="itn-section-title">{section.title}</h2>
              <span className="itn-section-sub">{section.subtitle}</span>
            </div>

            {section.cards.length === 0 ? (
              <div className="itn-section-empty-drop">
                Drop places here
              </div>
            ) : null}
          </div>
        ))}

        {/* Ghost "+ New Day" drop column while dragging */}
        {isAnyDragging ? (
          <div
            className={`itn-new-day-zone ${
              dropSectionId === "__new-day__" ? "is-drop-target" : ""
            }`}
            style={{
              left: `${newDayX}px`,
              top: "56px",
            }}
            onDragOver={(event) => handleSectionDragOver(event, "__new-day__")}
            onDragLeave={() => {
              setDropSectionId((curr) => (curr === "__new-day__" ? null : curr));
            }}
            onDrop={(event) => applyDrop(event, "day", nextDayLabel)}
          >
            <span style={{ fontSize: "22px", lineHeight: 1 }}>+</span>
            <span>Drop to create {nextDayLabel}</span>
          </div>
        ) : null}

        {/* Polaroid cards & "Make a plan" CTA tile */}
        {layout.cards.map((rect) => {
          if (rect.isCta) {
            return (
              <button
                key={rect.id}
                type="button"
                className="itn-cta-tile"
                data-board-card="true"
                disabled={busy}
                onClick={handleMakeAPlan}
                style={{
                  left: `${rect.x}px`,
                  top: `${rect.y}px`,
                  width: `${rect.w}px`,
                  height: `${rect.h}px`,
                  transform: `rotate(${rect.tilt}deg)`,
                }}
              >
                <div>
                  <div className="itn-cta-eyebrow">Ready to organize?</div>
                  <div className="itn-cta-title">Make a plan</div>
                  <p className="itn-cta-desc">
                    Group your favourites into balanced days with time-of-day
                    pacing and handwritten notes.
                  </p>
                </div>
                <span className="itn-cta-btn">
                  {busy ? "Planning…" : "Group into days →"}
                </span>
              </button>
            );
          }

          return (
            <BoardPolaroidCard
              key={rect.id}
              rect={rect}
              activeDestination={activeDestination}
              busy={busy}
              isDragging={String(draggingCardId) === String(rect.id)}
              isCardDropTarget={String(dropTargetCardId) === String(rect.id)}
              onDragStart={handleCardDragStart}
              onDragEnd={clearDragState}
              onCardDragOver={handleCardDragOver}
              onCardDragLeave={handleCardDragLeave}
              onCardDrop={(event, targetItem, targetRect) =>
                applyDrop(
                  event,
                  targetRect.sectionKind,
                  targetRect.day,
                  targetItem.id
                )
              }
              onToggleHeart={onToggleHeart}
              onSelectDetail={onSelectDetail}
            />
          );
        })}
      </div>

      {/* Bottom-left Zoom HUD */}
      <div className="itn-zoom-hud" data-board-ui="true" aria-label="Board zoom controls">
        <button
          type="button"
          className="itn-zoom-btn"
          onClick={handleZoomOut}
          aria-label="Zoom out"
          title="Zoom out"
        >
          −
        </button>
        <button
          type="button"
          className="itn-zoom-btn itn-zoom-pct"
          onClick={handleZoomReset}
          title="Reset to 100%"
        >
          {zoomPct}%
        </button>
        <button
          type="button"
          className="itn-zoom-btn"
          onClick={handleZoomIn}
          aria-label="Zoom in"
          title="Zoom in"
        >
          +
        </button>
        <span className="itn-zoom-divider" aria-hidden="true" />
        <button
          type="button"
          className="itn-zoom-btn"
          onClick={handleFit}
          title="Fit all cards"
        >
          Fit
        </button>
      </div>

      {/* Floating bottom prompt dock */}
      <div className="itn-dock" data-board-ui="true">
        <div className="itn-chips">
          {starterChips.map((chip) => (
            <button
              key={chip}
              type="button"
              className="itn-chip"
              disabled={busy || askBusy}
              onClick={() => runPrompt(chip)}
            >
              {chip}
            </button>
          ))}
        </div>

        <form className="itn-composer" onSubmit={handleFormSubmit}>
          <input
            type="text"
            className="itn-composer-input"
            value={promptInput}
            onChange={(event) => setPromptInput(event.target.value)}
            placeholder="Reshape the board or ask a question (e.g. Slow down Day 2, Where's good coffee?)"
            aria-label="Reshape board or ask a travel question"
          />
          <button
            type="submit"
            className={`itn-composer-send ${promptInput.trim() ? "ready" : ""}`}
            disabled={busy || askBusy || !promptInput.trim()}
            aria-label="Send prompt"
          >
            {busy || askBusy ? "…" : <UpArrowIcon />}
          </button>
        </form>
      </div>

      {/* Right-side Frosted Glass Ask Panel */}
      <AskPanel
        open={askOpen}
        busy={askBusy}
        data={askState}
        activeDestination={activeDestination}
        savedNames={savedNames}
        onClose={() => setAskOpen(false)}
        onToggleHeart={onToggleHeart}
        onSelectDetail={onSelectDetail}
        onDragStateChange={setExternalDragging}
      />
    </section>
  );
}
