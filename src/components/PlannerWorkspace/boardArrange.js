/**
 * Pure deterministic masonry layout engine for the 2D Itinerary Moodboard.
 * Groups items left-to-right into:
 *   1. Planned hotels (kind === 'stay' and no specific day, recommended first)
 *   2. Each unique day in order (Day 1, Day 2, ...)
 *   3. Favourites (unplanned non-stay items with no day) + "Make a plan" CTA tile
 */

export const DEFAULT_BOARD_CONFIG = {
  column: 248,
  gap: 24,
  columns: 2,
  boardGap: 112,
  headerHeight: 54,
  paddingX: 56,
  paddingY: 56,
};

function hashString(str) {
  const input = String(str || "card");
  let hash = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

export function cardTilt(id) {
  const h = hashString(id);
  // Subtle organic polaroid tilt between -1.6deg and +1.6deg
  const normalized = (h % 33) / 10 - 1.6;
  return Number(normalized.toFixed(2));
}

function parseDayNumber(dayLabel) {
  const match = String(dayLabel || "").match(/(\d+)/);
  return match ? Number(match[1]) : Number.POSITIVE_INFINITY;
}

export function getNextDayLabel(items) {
  let maxDay = 0;
  for (const item of items || []) {
    if (!item?.day) continue;
    const n = parseDayNumber(item.day);
    if (Number.isFinite(n) && n > maxDay) {
      maxDay = n;
    }
  }
  return `Day ${maxDay + 1}`;
}

function estimateCardHeight(item, columnWidth) {
  const h = hashString(item.id || item.name || item.title);
  // Slight deterministic aspect-ratio variation for tactile masonry rhythm
  const photoAspect =
    item.kind === "stay"
      ? 0.86 + (h % 3) * 0.04
      : 0.94 + (h % 4) * 0.05;

  const innerWidth = Math.max(180, columnWidth - 20);
  const photoHeight = Math.round(innerWidth * photoAspect);

  const title = item.name || item.title || "";
  const titleLines = title.length > 26 ? 2 : 1;
  const titleBlock = 16 + titleLines * 22;

  const hasMeta = Boolean(item.neighborhood || item.price || item.place);
  const metaBlock = hasMeta ? 20 : 0;

  const hasNote = Boolean(item.note && String(item.note).trim());
  const noteText = String(item.note || "");
  const noteLines = hasNote ? Math.min(3, Math.ceil(noteText.length / 26)) : 0;
  const noteBlock = hasNote ? 18 + noteLines * 19 : 0;

  // Polaroid top/bottom frame padding
  const framePadding = 26;
  return photoHeight + titleBlock + metaBlock + noteBlock + framePadding;
}

const CTA_HEIGHT = 278;

export function arrangeBoard(items = [], userConfig = {}) {
  const cfg = { ...DEFAULT_BOARD_CONFIG, ...userConfig };
  const safeItems = Array.isArray(items) ? items : [];

  const stays = [];
  const dayBuckets = new Map();
  const favourites = [];

  for (const item of safeItems) {
    if (!item) continue;
    const isStay = item.kind === "stay" || item.category === "stay";
    const dayLabel = item.day ? String(item.day).trim() : "";

    if (dayLabel) {
      if (!dayBuckets.has(dayLabel)) {
        dayBuckets.set(dayLabel, []);
      }
      dayBuckets.get(dayLabel).push(item);
    } else if (isStay) {
      stays.push(item);
    } else {
      favourites.push(item);
    }
  }

  // Recommended stays first (stable sort)
  stays.sort((a, b) => {
    const aRec = a.recommended ? 1 : 0;
    const bRec = b.recommended ? 1 : 0;
    return bRec - aRec;
  });

  // Sort day labels naturally: Day 1, Day 2, ... then any custom labels in insertion order
  const sortedDayKeys = Array.from(dayBuckets.keys()).sort((a, b) => {
    const na = parseDayNumber(a);
    const nb = parseDayNumber(b);
    if (na !== nb) return na - nb;
    return a.localeCompare(b);
  });

  const rawGroups = [];

  if (stays.length > 0) {
    rawGroups.push({
      id: "stays",
      kind: "stays",
      day: null,
      title: "Planned hotels",
      subtitle: `${stays.length} ${stays.length === 1 ? "stay" : "stays"}`,
      items: stays,
      includeCta: false,
    });
  }

  for (const dayKey of sortedDayKeys) {
    const dayItems = dayBuckets.get(dayKey) || [];
    rawGroups.push({
      id: `day-${dayKey.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`,
      kind: "day",
      day: dayKey,
      title: dayKey,
      subtitle: `${dayItems.length} ${dayItems.length === 1 ? "stop" : "stops"}`,
      items: dayItems,
      includeCta: false,
    });
  }

  if (favourites.length > 0 || rawGroups.length > 0) {
    rawGroups.push({
      id: "favourites",
      kind: "favourites",
      day: null,
      title: "Favourites",
      subtitle:
        favourites.length > 0
          ? `${favourites.length} unplanned`
          : "Drop here to unschedule",
      items: favourites,
      includeCta: favourites.length > 0,
    });
  }

  const sections = [];
  const cards = [];

  let cursorX = cfg.paddingX;
  let maxBottom = cfg.paddingY + cfg.headerHeight + 240;

  for (const group of rawGroups) {
    const totalTiles = group.items.length + (group.includeCta ? 1 : 0);
    const activeCols = Math.max(1, Math.min(cfg.columns, totalTiles || 1));
    const sectionWidth = activeCols * cfg.column + (activeCols - 1) * cfg.gap;
    const colHeights = new Array(activeCols).fill(0);
    const sectionCards = [];

    for (const item of group.items) {
      let bestCol = 0;
      for (let c = 1; c < activeCols; c += 1) {
        if (colHeights[c] < colHeights[bestCol]) {
          bestCol = c;
        }
      }

      const h = estimateCardHeight(item, cfg.column);
      const x = cursorX + bestCol * (cfg.column + cfg.gap);
      const y = cfg.paddingY + cfg.headerHeight + colHeights[bestCol];

      const rect = {
        id: item.id,
        item,
        sectionId: group.id,
        sectionKind: group.kind,
        day: group.day,
        isCta: false,
        x,
        y,
        w: cfg.column,
        h,
        tilt: cardTilt(item.id || item.name || item.title),
      };

      sectionCards.push(rect);
      cards.push(rect);
      colHeights[bestCol] += h + cfg.gap;
    }

    if (group.includeCta) {
      let bestCol = 0;
      for (let c = 1; c < activeCols; c += 1) {
        if (colHeights[c] < colHeights[bestCol]) {
          bestCol = c;
        }
      }

      const x = cursorX + bestCol * (cfg.column + cfg.gap);
      const y = cfg.paddingY + cfg.headerHeight + colHeights[bestCol];

      const ctaRect = {
        id: "__make-a-plan-cta__",
        item: null,
        sectionId: group.id,
        sectionKind: group.kind,
        day: null,
        isCta: true,
        x,
        y,
        w: cfg.column,
        h: CTA_HEIGHT,
        tilt: -0.6,
      };

      sectionCards.push(ctaRect);
      cards.push(ctaRect);
      colHeights[bestCol] += CTA_HEIGHT + cfg.gap;
    }

    const bodyHeight = Math.max(
      220,
      ...colHeights.map((ch) => Math.max(0, ch - cfg.gap))
    );
    const sectionHeight = cfg.headerHeight + bodyHeight;

    sections.push({
      id: group.id,
      kind: group.kind,
      day: group.day,
      title: group.title,
      subtitle: group.subtitle,
      count: group.items.length,
      x: cursorX,
      y: cfg.paddingY,
      w: sectionWidth,
      h: sectionHeight,
      cards: sectionCards,
    });

    maxBottom = Math.max(maxBottom, cfg.paddingY + sectionHeight);
    cursorX += sectionWidth + cfg.boardGap;
  }

  const totalWidth =
    sections.length > 0
      ? cursorX - cfg.boardGap + cfg.paddingX
      : cfg.paddingX * 2 + cfg.column;

  const bounds = {
    x: 0,
    y: 0,
    width: totalWidth,
    height: maxBottom + cfg.paddingY,
  };

  return { sections, cards, bounds };
}

export default arrangeBoard;
