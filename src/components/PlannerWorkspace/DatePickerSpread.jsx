import { useMemo, useState } from "react";
import { HandNote, MarkedText } from "./ScrapbookPrimitives.jsx";

const WEEKDAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
const MONTHS_SHORT = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
];
const MONTHS_LONG = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

function buildFallbackWindows(destination) {
  const place = destination || "this trip";
  return [
    {
      label: "Spring bloom",
      dates: "Apr 10 – Apr 15",
      season_note: `Mild mornings and unhurried café terraces in ${place}.`,
      highlight: "Sweet spot",
    },
    {
      label: "Autumn foliage",
      dates: "Oct 16 – Oct 21",
      season_note: "Golden late-afternoon light and crisp walking weather.",
      highlight: "Best light",
    },
    {
      label: "Shoulder season",
      dates: "May 18 – May 23",
      season_note: "Longer days with quieter streets and softer hotel rates.",
      highlight: "Fewer crowds",
    },
  ];
}

function formatRange(start, end) {
  if (!start) return "";
  const sMonth = MONTHS_SHORT[start.getMonth()];
  const sDay = start.getDate();
  if (!end) {
    return `${sMonth} ${sDay}`;
  }
  const eMonth = MONTHS_SHORT[end.getMonth()];
  const eDay = end.getDate();
  if (
    start.getMonth() === end.getMonth() &&
    start.getFullYear() === end.getFullYear()
  ) {
    return `${sMonth} ${sDay} – ${eDay}, ${end.getFullYear()}`;
  }
  return `${sMonth} ${sDay} – ${eMonth} ${eDay}, ${end.getFullYear()}`;
}

function isSameDay(a, b) {
  if (!a || !b) return false;
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

export default function DatePickerSpread({
  destination,
  dateWindows,
  selectedDates,
  onSelectDates,
  onInteract,
}) {
  const today = useMemo(() => {
    const d = new Date();
    d.setHours(0, 0, 0, 0);
    return d;
  }, []);

  // Properly handle year rollover if we ever advance months; default to current month
  // so today and upcoming weeks are immediately clickable.
  const initialCalendarDate = useMemo(() => {
    if (today.getDate() > 24) {
      return new Date(today.getFullYear(), today.getMonth() + 1, 1);
    }
    return new Date(today.getFullYear(), today.getMonth(), 1);
  }, [today]);

  const [viewYear, setViewYear] = useState(() =>
    initialCalendarDate.getFullYear()
  );
  const [viewMonth, setViewMonth] = useState(() =>
    initialCalendarDate.getMonth()
  );
  const [rangeStart, setRangeStart] = useState(null);
  const [rangeEnd, setRangeEnd] = useState(null);

  const windows = useMemo(() => {
    if (Array.isArray(dateWindows) && dateWindows.length > 0) {
      return dateWindows.slice(0, 4);
    }
    return buildFallbackWindows(destination);
  }, [dateWindows, destination]);

  const calendarCells = useMemo(() => {
    const firstOfMonth = new Date(viewYear, viewMonth, 1);
    const startWeekday = firstOfMonth.getDay();
    const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
    const cells = [];

    for (let i = 0; i < startWeekday; i += 1) {
      cells.push(null);
    }
    for (let day = 1; day <= daysInMonth; day += 1) {
      cells.push(new Date(viewYear, viewMonth, day));
    }
    return cells;
  }, [viewYear, viewMonth]);

  const isViewingCurrentOrPastMonth =
    viewYear < today.getFullYear() ||
    (viewYear === today.getFullYear() && viewMonth <= today.getMonth());

  const handlePrevMonth = (event) => {
    event.stopPropagation();
    if (isViewingCurrentOrPastMonth) return;
    if (viewMonth === 0) {
      setViewMonth(11);
      setViewYear((y) => y - 1);
    } else {
      setViewMonth((m) => m - 1);
    }
  };

  const handleNextMonth = (event) => {
    event.stopPropagation();
    if (viewMonth === 11) {
      setViewMonth(0);
      setViewYear((y) => y + 1);
    } else {
      setViewMonth((m) => m + 1);
    }
  };

  const handleDayClick = (event, dateObj) => {
    event.stopPropagation();
    if (!dateObj) return;
    onInteract?.();

    if (!rangeStart || (rangeStart && rangeEnd)) {
      setRangeStart(dateObj);
      setRangeEnd(null);
      return;
    }

    let start = rangeStart;
    let end = dateObj;
    if (end.getTime() < start.getTime()) {
      start = dateObj;
      end = rangeStart;
    }
    setRangeStart(start);
    setRangeEnd(end);
    const label = formatRange(start, end);
    onSelectDates?.(label);
  };

  return (
    <section
      className="sb-spread sb-spread-dates"
      aria-label={`When to visit ${destination || "destination"}`}
    >
      <div className="sb-spread-kicker">
        <span>04 · Timing &amp; Seasons</span>
        {selectedDates ? (
          <span className="sb-spread-pill">{selectedDates}</span>
        ) : (
          <span className="sb-spread-pill">Pick a window</span>
        )}
      </div>

      <div className="sb-spread-header">
        <h3 className="sb-spread-title">
          <MarkedText
            text={`When to go to ==${destination || "wander"}==`}
            stroke="#FFE47A"
          />
        </h3>
        <HandNote text="tap a season or pick dates" tilt={-2} arrow="down-left" />
      </div>

      <div className="sb-dates-layout">
        <div className="sb-date-windows">
          {windows.map((win, index) => {
            const windowLabel = win.dates || win.label;
            const isSelected =
              Boolean(selectedDates) &&
              (selectedDates === windowLabel || selectedDates === win.label);
            return (
              <button
                key={`${win.label}-${index}`}
                type="button"
                className={`sb-window-card ${isSelected ? "is-selected" : ""}`}
                onClick={(event) => {
                  event.stopPropagation();
                  onInteract?.();
                  setRangeStart(null);
                  setRangeEnd(null);
                  onSelectDates?.(windowLabel);
                }}
              >
                <div className="sb-window-label">
                  {win.label}
                  {win.highlight ? (
                    <span
                      style={{
                        marginLeft: "8px",
                        fontSize: "11px",
                        fontWeight: 600,
                        color: "#8a6700",
                        background: "#fff4c2",
                        padding: "2px 7px",
                        borderRadius: "999px",
                      }}
                    >
                      {win.highlight}
                    </span>
                  ) : null}
                </div>
                {win.dates ? (
                  <div className="sb-window-dates">{win.dates}</div>
                ) : null}
                {win.season_note ? (
                  <div className="sb-window-note">{win.season_note}</div>
                ) : null}
              </button>
            );
          })}
        </div>

        <div className="sb-calendar-box">
          <div className="sb-cal-head">
            <button
              type="button"
              className="sb-cal-nav-btn"
              onClick={handlePrevMonth}
              disabled={isViewingCurrentOrPastMonth}
              aria-label="Previous month"
            >
              ‹
            </button>
            <span className="sb-cal-month">
              {MONTHS_LONG[viewMonth]} {viewYear}
            </span>
            <button
              type="button"
              className="sb-cal-nav-btn"
              onClick={handleNextMonth}
              aria-label="Next month"
            >
              ›
            </button>
          </div>

          <div className="sb-cal-weekdays">
            {WEEKDAYS.map((wd) => (
              <span key={wd} className="sb-cal-weekday">
                {wd}
              </span>
            ))}
          </div>

          <div className="sb-cal-grid">
            {calendarCells.map((cell, idx) => {
              if (!cell) {
                return <span key={`empty-${idx}`} aria-hidden="true" />;
              }
              const isPast = cell.getTime() < today.getTime();
              const isStart = isSameDay(cell, rangeStart);
              const isEnd = isSameDay(cell, rangeEnd);
              const inRange =
                rangeStart &&
                rangeEnd &&
                cell.getTime() > rangeStart.getTime() &&
                cell.getTime() < rangeEnd.getTime();

              return (
                <button
                  key={`${cell.getFullYear()}-${cell.getMonth()}-${cell.getDate()}`}
                  type="button"
                  disabled={isPast}
                  className={`sb-cal-day ${isStart || isEnd ? "is-edge" : ""} ${
                    inRange ? "is-in-range" : ""
                  }`}
                  onClick={(event) => handleDayClick(event, cell)}
                  aria-label={cell.toDateString()}
                >
                  {cell.getDate()}
                </button>
              );
            })}
          </div>

          <div className="sb-cal-footer">
            <span>
              {rangeStart && !rangeEnd
                ? `Start: ${formatRange(rangeStart)} — pick end date`
                : selectedDates
                ? `Selected: ${selectedDates}`
                : "Click start & end dates"}
            </span>
            {rangeStart || rangeEnd ? (
              <button
                type="button"
                className="sb-cal-nav-btn"
                style={{ width: "auto", padding: "0 10px", fontSize: "11px" }}
                onClick={(event) => {
                  event.stopPropagation();
                  setRangeStart(null);
                  setRangeEnd(null);
                }}
              >
                Clear
              </button>
            ) : null}
          </div>
        </div>
      </div>
    </section>
  );
}
