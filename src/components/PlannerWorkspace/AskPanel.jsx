import { SaveHeart, usePhoto } from "./ScrapbookPrimitives.jsx";

export const PLANNER_ITEM_MIME = "application/x-planner-item";

function buildAskItem(place, destination, index) {
  const name = place?.name || place?.title || `Place ${index + 1}`;
  const kind = place?.kind === "stay" || place?.category === "stay" ? "stay" : "place";
  const slug = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return {
    id: place?.id || `ask-${slug || index}-${Date.now().toString(36)}`,
    name,
    title: name,
    subject: place?.subject || (destination ? `${name} ${destination}` : name),
    place: place?.place || destination || "",
    kind,
    day: null,
    time: place?.time || null,
    note: place?.note || place?.summary || "",
    photoUrl: place?.photoUrl || place?.photo_url || "",
    neighborhood: place?.neighborhood || "",
    price: place?.price || "",
    addedAt: Date.now(),
  };
}

function AskPolaroid({
  place,
  index,
  destination,
  saved,
  onToggleHeart,
  onSelectDetail,
  onDragStateChange,
}) {
  const name = place?.name || place?.title || "Suggested spot";
  const subject = place?.subject || (destination ? `${name} ${destination}` : name);
  const initialUrl = place?.photoUrl || place?.photo_url || "";
  const resolvedPhoto = usePhoto(subject, "named", initialUrl);

  const normalized = {
    ...buildAskItem(place, destination, index),
    photoUrl: resolvedPhoto || initialUrl,
  };

  const handleDragStart = (event) => {
    event.dataTransfer.effectAllowed = "copy";
    event.dataTransfer.setData(PLANNER_ITEM_MIME, JSON.stringify(normalized));
    event.dataTransfer.setData("text/plain", name);
    onDragStateChange?.(true);
  };

  const handleDragEnd = () => {
    onDragStateChange?.(false);
  };

  return (
    <article
      className="pl-ask-polaroid"
      draggable="true"
      onDragStart={handleDragStart}
      onDragEnd={handleDragEnd}
      onClick={() => onSelectDetail?.(normalized)}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onSelectDetail?.(normalized);
        }
      }}
      title="Drag onto a Day column or click for details"
    >
      <div className="pl-ask-polaroid-photo-wrap">
        {resolvedPhoto ? (
          <img
            src={resolvedPhoto}
            alt={name}
            className="pl-ask-polaroid-photo"
            loading="lazy"
          />
        ) : (
          <div className="itn-card-photo-placeholder" aria-hidden="true">
            {name.slice(0, 1).toUpperCase()}
          </div>
        )}
        <div className="pl-ask-polaroid-heart">
          <SaveHeart
            item={normalized}
            saved={saved}
            onToggle={() => onToggleHeart?.(normalized)}
          />
        </div>
      </div>
      <div className="pl-ask-polaroid-name">{name}</div>
      {place?.note ? (
        <div className="pl-ask-polaroid-note">{place.note}</div>
      ) : null}
    </article>
  );
}

export default function AskPanel({
  open = false,
  busy = false,
  data = null,
  activeDestination = "",
  savedNames = null,
  onClose,
  onToggleHeart,
  onSelectDetail,
  onDragStateChange,
}) {
  if (!open) return null;

  const question = data?.question || "";
  const answer = data?.answer || "";
  const places = Array.isArray(data?.places) ? data.places : [];
  const error = data?.error || "";

  return (
    <aside
      className="pl-ask"
      data-board-ui="true"
      aria-label="Ask travel assistant"
    >
      <div className="pl-ask-head">
        <div>
          <div className="pl-ask-label">Notebook answer</div>
          <h3 className="pl-ask-question">{question || "Ask about your trip"}</h3>
        </div>
        <button
          type="button"
          className="pl-ask-close"
          onClick={onClose}
          aria-label="Close Ask panel"
        >
          ×
        </button>
      </div>

      <div className="pl-ask-body">
        {busy ? (
          <div className="pl-ask-loading" role="status">
            <span className="pl-ask-dots" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
            <span>Scouting ideas…</span>
          </div>
        ) : null}

        {!busy && error ? (
          <div className="pl-ask-error" role="alert">
            {error}
          </div>
        ) : null}

        {!busy && answer ? <p className="pl-ask-answer">{answer}</p> : null}

        {!busy && places.length > 0 ? (
          <div>
            <div className="pl-ask-places-head">
              <span>Suggested places ({places.length})</span>
              <span className="pl-ask-places-hint">Drag onto any day</span>
            </div>
            <div className="pl-ask-grid" style={{ marginTop: "10px" }}>
              {places.map((place, index) => {
                const key = (place?.name || place?.title || "").trim().toLowerCase();
                const isSaved = Boolean(savedNames && key && savedNames.has(key));
                return (
                  <AskPolaroid
                    key={place?.id || `${key}-${index}`}
                    place={place}
                    index={index}
                    destination={activeDestination}
                    saved={isSaved}
                    onToggleHeart={onToggleHeart}
                    onSelectDetail={onSelectDetail}
                    onDragStateChange={onDragStateChange}
                  />
                );
              })}
            </div>
          </div>
        ) : null}
      </div>
    </aside>
  );
}
