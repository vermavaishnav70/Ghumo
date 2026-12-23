import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "../../context/AuthContext.jsx";
import {
  detectBrowserCurrency,
  formatCurrencyAmount,
  getBudgetSliderConfig,
  sliderValueToUsd,
  usdToSliderValue,
} from "../../utils/currency.js";
import {
  analyzeTripIntake,
  approveTripBooking,
  askPlannerBoard,
  deleteSavedPlace,
  editTrip,
  exploreDestination,
  fetchAmbientWeather,
  getPlannerJournal,
  listPlannerJournals,
  listSavedItineraries,
  listSavedPlaces,
  planTripStream,
  runItineraryBoardAgent,
  saveItinerary,
  selectTripOptions,
  submitTripFeedback,
  upsertPlannerJournal,
  upsertSavedPlace,
} from "../../utils/apiService.js";
import AuthPrompt from "../AuthPrompt/index.jsx";
import { ClockIcon, GhumoMark } from "../Common/Icons.jsx";
import BookingsView from "./BookingsView.jsx";
import ChatView from "./ChatView.jsx";
import ExploreView from "./ExploreView.jsx";
import ItineraryView from "./ItineraryView.jsx";
import PlaceDetailSheet from "./PlaceDetailSheet.jsx";
import { SavedIsland } from "./ScrapbookPrimitives.jsx";
import "./style.css";

const SESSION_KEY = "ghumo_planner_workspace_v2";
const LEGACY_SESSION_KEY = "ghumo_planner_workspace_v1";
const JOURNALS_KEY = "ghumo_planner_journals_v1";

const DEFAULT_BUDGET_USD = 1200;

const getBudgetTierFromAmount = (amount) => {
  const value = Number(amount) || DEFAULT_BUDGET_USD;
  if (value <= 1200) return "Low";
  if (value <= 3800) return "Medium";
  return "High";
};

const PlusIcon = () => (
  <svg
    width="16"
    height="16"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    aria-hidden="true"
  >
    <path d="M12 5v14M5 12h14" />
  </svg>
);

const normalizeBoardItem = (raw, fallbackDest = "") => {
  if (!raw) return null;
  const name = raw.name || raw.title || "Saved place";
  const slug = String(name)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");
  const kind = raw.kind === "stay" ? "stay" : "place";
  const id = raw.id || `${kind}-${slug || Date.now()}`;
  return {
    ...raw,
    id,
    name,
    title: raw.title || name,
    subject:
      raw.subject || (fallbackDest ? `${name} ${fallbackDest}` : name),
    place: raw.place || raw.neighborhood || fallbackDest || "",
    kind,
    day: raw.day ?? null,
    time: raw.time ?? null,
    note: raw.note || raw.subtitle || "",
    photoUrl: raw.photoUrl || raw.photo_url || raw.image_url || "",
    price: raw.price || raw.estimated_price || "",
    neighborhood: raw.neighborhood || raw.place || fallbackDest || "",
    recommended: Boolean(raw.recommended),
    stickers: Array.isArray(raw.stickers) ? raw.stickers : [],
    addedAt: raw.addedAt || Date.now(),
  };
};

const mapActivityTimeToSlot = (rawTime) => {
  const text = String(rawTime || "").trim().toLowerCase();
  if (!text) return "Afternoon";
  if (text.includes("morning") || text.includes("breakfast") || text.includes("sunrise")) {
    return "Morning";
  }
  if (text.includes("afternoon") || text.includes("lunch") || text.includes("midday")) {
    return "Afternoon";
  }
  if (text.includes("evening") || text.includes("sunset") || text.includes("dinner")) {
    return "Evening";
  }
  if (text.includes("night") || text.includes("late")) {
    return "Night";
  }
  const match = text.match(/(\d{1,2})(?::(\d{2}))?\s*(am|pm)?/);
  if (match) {
    let hour = Number(match[1]);
    const meridiem = match[3];
    if (meridiem === "pm" && hour < 12) hour += 12;
    if (meridiem === "am" && hour === 12) hour = 0;
    if (hour < 12) return "Morning";
    if (hour < 17) return "Afternoon";
    if (hour < 21) return "Evening";
    return "Night";
  }
  return "Afternoon";
};

const normalizeDayLabel = (rawDay, dayIndex) => {
  const match = String(rawDay || "").match(/day\s*(\d+)/i);
  if (match) return `Day ${match[1]}`;
  return `Day ${dayIndex + 1}`;
};

const getTripPlanSignature = (tripData, destination = "") => {
  if (!tripData || !Array.isArray(tripData.itinerary) || !tripData.itinerary.length) {
    return "";
  }
  const firstAct = tripData.itinerary[0]?.activities?.[0]?.name || "";
  const stayCount = Array.isArray(tripData.stays) ? tripData.stays.length : 0;
  return `${destination}|${tripData.itinerary.length}|${stayCount}|${firstAct}`;
};

const buildBoardItemsFromTripData = (tripData, destination = "") => {
  if (!tripData) return [];
  const dest = String(destination || "").trim();
  const currency = String(
    tripData?.cost_breakdown?.currency || "USD"
  ).toUpperCase();
  const selectedStayId = tripData?.booking_state?.selected_stay_id || null;
  const generated = [];
  const seenKeys = new Set();

  // 1. Add recommended / selected stay + top runner-up into "Planned hotels" (day: null, kind: "stay")
  const rawStays = Array.isArray(tripData.stays) ? tripData.stays : [];
  const orderedStays = [...rawStays].sort((a, b) => {
    const aSel = a?.id && a.id === selectedStayId ? 2 : a?.recommended ? 1 : 0;
    const bSel = b?.id && b.id === selectedStayId ? 2 : b?.recommended ? 1 : 0;
    return bSel - aSel;
  });

  for (const stay of orderedStays.slice(0, 2)) {
    if (!stay?.name) continue;
    const normKey = `stay:${stay.name.trim().toLowerCase()}`;
    if (seenKeys.has(normKey)) continue;
    seenKeys.add(normKey);

    const stayCurrency = String(stay.currency || currency).toUpperCase();
    const priceLabel =
      Number(stay.price_per_night) > 0
        ? `${formatCurrencyAmount(stay.price_per_night, stayCurrency)}/nt`
        : "";
    const stayId =
      stay.id && String(stay.id).startsWith("stay-")
        ? stay.id
        : `stay-${stay.id || stay.name.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;

    const item = normalizeBoardItem(
      {
        id: stayId,
        kind: "stay",
        name: stay.name,
        title: stay.name,
        subject: `${stay.name} ${dest} hotel`.trim(),
        neighborhood: stay.neighborhood || dest,
        place: dest || stay.neighborhood || "",
        day: null,
        time: null,
        note: stay.fit_reason || stay.property_type || "",
        price: priceLabel,
        estimated_price: priceLabel,
        recommended: Boolean(
          stay.recommended || (selectedStayId && stay.id === selectedStayId)
        ),
        trust_level: stay.trust_level || "ESTIMATED",
        provider_url: stay.booking_url || stay.source_url || null,
        source: "trip_plan",
      },
      dest
    );
    if (item) generated.push(item);
  }

  // 2. Add each day's activities into Day 1, Day 2, ... columns
  const days = Array.isArray(tripData.itinerary) ? tripData.itinerary : [];
  days.forEach((dayPlan, dayIdx) => {
    const dayLabel = normalizeDayLabel(dayPlan?.day, dayIdx);
    const activities = Array.isArray(dayPlan?.activities)
      ? dayPlan.activities
      : [];
    activities.forEach((act, actIdx) => {
      if (!act?.name) return;
      const normKey = `place:${act.name.trim().toLowerCase()}`;
      if (seenKeys.has(normKey)) return;
      seenKeys.add(normKey);

      const priceLabel =
        Number(act.price) > 0
          ? formatCurrencyAmount(act.price, currency)
          : "";
      const slug = act.name
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-|-$/g, "");
      const item = normalizeBoardItem(
        {
          id: `plan-d${dayIdx + 1}-${actIdx + 1}-${slug || actIdx}`,
          kind: "place",
          name: act.name,
          title: act.name,
          subject: `${act.name} ${act.location || dest}`.trim(),
          neighborhood: act.location || dest,
          place: dest || act.location || "",
          day: dayLabel,
          time: mapActivityTimeToSlot(act.time),
          note: act.description || "",
          price: priceLabel,
          estimated_price: priceLabel,
          source: "trip_plan",
        },
        dest
      );
      if (item) generated.push(item);
    });
  });

  return generated;
};

const mergeTripPlanIntoBoard = (
  prevItems = [],
  tripData,
  destination = "",
  { replaceScheduled = false } = {}
) => {
  const planItems = buildBoardItemsFromTripData(tripData, destination);
  if (!planItems.length) return prevItems;

  const safePrev = Array.isArray(prevItems) ? prevItems : [];

  if (replaceScheduled) {
    // Keep manually hearted items (preserving photos/notes), replace previous auto-seeded trip_plan items
    const keptManual = safePrev.filter((item) => item?.source !== "trip_plan");
    const planByName = new Map(
      planItems.map((p) => [
        String(p.name || p.title || "").trim().toLowerCase(),
        p,
      ])
    );

    const merged = [];
    const seenNames = new Set();

    // If a manually hearted item is also in the new plan, preserve its photo/id while adopting the scheduled day/time
    for (const item of keptManual) {
      const key = String(item.name || item.title || "").trim().toLowerCase();
      const match = planByName.get(key);
      if (match) {
        merged.push({
          ...match,
          ...item,
          day: match.day ?? item.day ?? null,
          time: match.time ?? item.time ?? null,
          recommended: match.recommended || item.recommended,
        });
        seenNames.add(key);
      } else {
        merged.push(item);
        if (key) seenNames.add(key);
      }
    }

    for (const planItem of planItems) {
      const key = String(planItem.name || planItem.title || "")
        .trim()
        .toLowerCase();
      if (!seenNames.has(key)) {
        merged.push(planItem);
        seenNames.add(key);
      }
    }

    return merged;
  }

  // Non-destructive seed (used when hydrating a session/journal that has a plan but no scheduled day cards yet)
  const hasScheduled = safePrev.some((item) => Boolean(item?.day));
  if (hasScheduled) return safePrev;

  const seenIds = new Set(safePrev.map((item) => item.id));
  const seenNames = new Set(
    safePrev.map((item) =>
      String(item.name || item.title || "").trim().toLowerCase()
    )
  );
  const merged = [...safePrev];
  for (const planItem of planItems) {
    const key = String(planItem.name || planItem.title || "")
      .trim()
      .toLowerCase();
    if (!seenIds.has(planItem.id) && !seenNames.has(key)) {
      merged.push(planItem);
      seenIds.add(planItem.id);
      seenNames.add(key);
    }
  }
  return merged;
};

const loadSessionState = () => {
  try {
    const raw =
      sessionStorage.getItem(SESSION_KEY) ||
      sessionStorage.getItem(LEGACY_SESSION_KEY);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
};

const loadLocalJournals = () => {
  try {
    const raw = localStorage.getItem(JOURNALS_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
};

const DEFAULT_AUTH_COPY =
  "Sign in with Google or an email magic link to explore destinations, chat with Ghumo, and build itineraries.";

const PlannerWorkspace = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const { accessToken, loading: authLoading, refreshSession, signOut, user } =
    useAuth();

  const initialSession = useMemo(() => loadSessionState(), []);
  const [ambientWeather, setAmbientWeather] = useState(null);
  const [spreads, setSpreads] = useState(initialSession.spreads || []);
  const [boardItems, setBoardItems] = useState(() => {
    const raw =
      initialSession.boardItems || initialSession.heartedItems || [];
    return raw
      .map((item) =>
        normalizeBoardItem(item, initialSession.activeDestination || "")
      )
      .filter(Boolean);
  });
  const [activeDestination, setActiveDestination] = useState(
    initialSession.activeDestination ||
      initialSession.spreads?.[initialSession.spreads.length - 1]?.destination ||
      initialSession.activeTripRequest?.destination ||
      ""
  );
  const [dates, setDates] = useState(initialSession.dates || "");
  const [budgetAmount, setBudgetAmount] = useState(() => {
    const parsed = Number(initialSession.budgetAmount);
    if (!Number.isFinite(parsed) || parsed <= 0) {
      return DEFAULT_BUDGET_USD;
    }
    return Math.max(100, Math.min(12000, parsed));
  });
  const [budgetCurrency, setBudgetCurrency] = useState(() =>
    String(
      initialSession.budgetCurrency ||
        initialSession.activeTripData?.cost_breakdown?.currency ||
        detectBrowserCurrency() ||
        "USD"
    ).toUpperCase()
  );
  const [generalAnswer, setGeneralAnswer] = useState(null);
  const [messages, setMessages] = useState(initialSession.messages || []);
  const [intakeSpec, setIntakeSpec] = useState(
    initialSession.intakeSpec || null
  );
  const [intakeAnswers, setIntakeAnswers] = useState(
    initialSession.intakeAnswers || {}
  );
  const [lastPrompt, setLastPrompt] = useState(initialSession.lastPrompt || "");
  const [activeTripRequest, setActiveTripRequest] = useState(
    initialSession.activeTripRequest || null
  );
  const [activeTripData, setActiveTripData] = useState(
    initialSession.activeTripData || null
  );
  const [initialSelections, setInitialSelections] = useState(null);
  const [selectedDetailItem, setSelectedDetailItem] = useState(null);
  const [hubTab, setHubTab] = useState("timeline");
  const [journalsOpen, setJournalsOpen] = useState(false);
  const [localJournals, setLocalJournals] = useState(loadLocalJournals);
  const [remoteJournals, setRemoteJournals] = useState([]);
  const [activeJournalId, setActiveJournalId] = useState(
    initialSession.activeJournalId || null
  );
  const [remoteTrips, setRemoteTrips] = useState([]);

  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [authModalCopy, setAuthModalCopy] = useState(DEFAULT_AUTH_COPY);

  const [exploring, setExploring] = useState(false);
  const [exploreError, setExploreError] = useState("");
  const [sendingChat, setSendingChat] = useState(false);
  const [liveStep, setLiveStep] = useState("");
  const [chatError, setChatError] = useState("");
  const [boardBusy, setBoardBusy] = useState(false);
  const [boardError, setBoardError] = useState("");
  const [updatingOptions, setUpdatingOptions] = useState(false);
  const [approvingBooking, setApprovingBooking] = useState(false);
  const [reshaping, setReshaping] = useState(false);
  const [savingTrip, setSavingTrip] = useState(false);
  const [saveMessage, setSaveMessage] = useState("");
  const [bookingsError, setBookingsError] = useState("");

  const activeMode =
    location.pathname.startsWith("/bookings") ||
    location.pathname.includes("/planner/bookings")
      ? "bookings"
      : location.pathname.startsWith("/itinerary") ||
          location.pathname.includes("/planner/itinerary")
        ? "itinerary"
        : location.pathname.startsWith("/chat") ||
            location.pathname === "/planner" ||
            location.pathname === "/planner/"
          ? "chat"
          : "explore";

  const heartedIds = useMemo(
    () => new Set(boardItems.map((item) => item.id)),
    [boardItems]
  );

  const explorePrompts = useMemo(
    () =>
      spreads
        .map((s) => s?.query || s?.destination || s?.headline)
        .filter(Boolean)
        .slice(0, 8),
    [spreads]
  );

  // Track latest boardItems & which trip plan signature was already synced into boardItems
  const boardItemsRef = useRef(boardItems);
  boardItemsRef.current = boardItems;
  const lastSyncedTripSigRef = useRef("");

  // Hydrate Itinerary Board automatically if an active trip plan exists without scheduled day cards yet
  useEffect(() => {
    if (!activeTripData) return;
    const dest =
      activeTripRequest?.destination || activeDestination || "";
    const sig = getTripPlanSignature(activeTripData, dest);
    if (!sig || lastSyncedTripSigRef.current === sig) return;
    lastSyncedTripSigRef.current = sig;
    setBoardItems((prev) =>
      mergeTripPlanIntoBoard(prev, activeTripData, dest, {
        replaceScheduled: false,
      })
    );
  }, [activeDestination, activeTripData, activeTripRequest?.destination]);

  // Track how many user chat turns have already been carried into Explore
  const lastExploredChatCountRef = useRef(
    initialSession.spreads?.length
      ? (initialSession.messages || []).filter((m) => m.role === "user").length
      : 0
  );

  // Close sign-in modal automatically once authenticated
  useEffect(() => {
    if (user && accessToken && authModalOpen) {
      setAuthModalOpen(false);
    }
  }, [accessToken, authModalOpen, user]);

  // Allow Escape key to dismiss the sign-in modal
  useEffect(() => {
    if (!authModalOpen) return undefined;
    const handleKeyDown = (event) => {
      if (event.key === "Escape") {
        setAuthModalOpen(false);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [authModalOpen]);

  const requireAuth = useCallback(
    (reason = DEFAULT_AUTH_COPY) => {
      if (user && accessToken) {
        return true;
      }
      if (authLoading) {
        return false;
      }
      setAuthModalCopy(reason);
      setAuthModalOpen(true);
      return false;
    },
    [accessToken, authLoading, user]
  );

  const handleAuthError = useCallback(
    async (error) => {
      if (
        error?.status === 401 ||
        String(error?.message || "")
          .toLowerCase()
          .includes("authentication required")
      ) {
        const refreshed = await refreshSession().catch(() => null);
        if (!refreshed?.access_token) {
          await signOut().catch(() => {});
          setAuthModalCopy(
            "Your session expired. Sign in again to send requests."
          );
          setAuthModalOpen(true);
          return true;
        }
        return false;
      }
      return false;
    },
    [refreshSession, signOut]
  );

  // Sync budget currency when a newly planned trip specifies its local currency
  const activeTripCurrency = activeTripData?.cost_breakdown?.currency || null;
  useEffect(() => {
    if (activeTripCurrency) {
      setBudgetCurrency(String(activeTripCurrency).toUpperCase());
    }
  }, [activeTripCurrency]);

  // Persist workspace across tab switches & reloads
  useEffect(() => {
    try {
      sessionStorage.setItem(
        SESSION_KEY,
        JSON.stringify({
          spreads: spreads.slice(-6),
          boardItems,
          activeDestination,
          dates,
          budgetAmount,
          budgetCurrency,
          messages: messages.slice(-24),
          intakeSpec,
          intakeAnswers,
          lastPrompt,
          activeJournalId,
          activeTripRequest,
          activeTripData,
        })
      );
    } catch {
      // Ignore storage quota errors
    }
  }, [
    spreads,
    boardItems,
    activeDestination,
    dates,
    budgetAmount,
    budgetCurrency,
    messages,
    intakeSpec,
    intakeAnswers,
    lastPrompt,
    activeJournalId,
    activeTripRequest,
    activeTripData,
  ]);

  // Ambient weather lookup (public read-only endpoint; only uses geolocation if already granted)
  useEffect(() => {
    let active = true;
    const loadAmbient = async () => {
      try {
        if (navigator.permissions?.query && navigator.geolocation) {
          const perm = await navigator.permissions.query({
            name: "geolocation",
          });
          if (perm.state === "granted") {
            navigator.geolocation.getCurrentPosition(
              async (pos) => {
                const weatherData = await fetchAmbientWeather({
                  lat: pos.coords.latitude,
                  lon: pos.coords.longitude,
                });
                if (active && weatherData) setAmbientWeather(weatherData);
              },
              async () => {
                const fallback = await fetchAmbientWeather({});
                if (active && fallback) setAmbientWeather(fallback);
              },
              { timeout: 3000 }
            );
            return;
          }
        }
      } catch {
        // Ignore permissions error and fall back cleanly
      }

      const fallback = await fetchAmbientWeather({});
      if (active && fallback) setAmbientWeather(fallback);
    };

    loadAmbient();
    return () => {
      active = false;
    };
  }, []);

  // Load saved Supabase trips, journals, and saved places when signed in
  const userId = user?.id || null;
  const accessTokenRef = useRef(accessToken);
  accessTokenRef.current = accessToken;

  useEffect(() => {
    const token = accessTokenRef.current;
    if (!userId || !token) {
      setRemoteTrips([]);
      setRemoteJournals([]);
      return;
    }
    listSavedItineraries(token)
      .then((list) => {
        if (Array.isArray(list)) setRemoteTrips(list.slice(0, 8));
      })
      .catch(() => {});

    listPlannerJournals(token)
      .then((list) => {
        if (Array.isArray(list)) setRemoteJournals(list.slice(0, 10));
      })
      .catch(() => {});

    listSavedPlaces(token)
      .then((list) => {
        if (!Array.isArray(list) || !list.length) return;
        const remotePlaces = list
          .map((item) => normalizeBoardItem(item.place, item.destination || ""))
          .filter(Boolean);
        setBoardItems((prev) => {
          const seen = new Set(prev.map((p) => p.id));
          const merged = [...prev];
          for (const remoteItem of remotePlaces) {
            if (!seen.has(remoteItem.id)) {
              merged.push(remoteItem);
              seen.add(remoteItem.id);
            }
          }
          return merged;
        });
      })
      .catch(() => {});
  }, [userId]);

  const syncRemoteJournal = useCallback(
    async ({
      title,
      nextDestination = activeDestination,
      nextSpreads = spreads,
      nextMessages = messages,
      nextTripRequest = activeTripRequest,
      nextTripData = activeTripData,
      nextBoardItems = boardItems,
      nextDates = dates,
    }) => {
      if (!accessToken || !title) return;
      try {
        const saved = await upsertPlannerJournal({
          accessToken,
          journal_id: activeJournalId,
          title,
          active_destination: nextDestination || null,
          spreads: nextSpreads.slice(-6),
          messages: nextMessages.slice(-24).map((m) => ({
            role: m.role,
            content: m.content,
          })),
          trip_request: nextTripRequest,
          trip_data: nextTripData,
          board_items: nextBoardItems,
          dates: nextDates || null,
        });
        if (saved?.id) {
          setActiveJournalId(saved.id);
          setRemoteJournals((prev) => {
            const summary = {
              id: saved.id,
              title: saved.title,
              active_destination: saved.active_destination,
              created_at: saved.created_at,
              updated_at: saved.updated_at,
            };
            return [summary, ...prev.filter((j) => j.id !== saved.id)].slice(
              0,
              10
            );
          });
        }
      } catch {
        // Non-blocking sync
      }
    },
    [
      accessToken,
      activeDestination,
      activeJournalId,
      activeTripData,
      activeTripRequest,
      boardItems,
      dates,
      messages,
      spreads,
    ]
  );

  const snapshotCurrentJournal = useCallback(
    (req, tripData, overrideBoardItems = null) => {
      if (!req?.destination || !tripData) return;
      const itemsToSave = overrideBoardItems || boardItemsRef.current;
      const title = `${req.destination} · ${req.number_of_days || 3} Days`;
      const entry = {
        id: `journal-${Date.now()}`,
        title,
        updatedAt: new Date().toLocaleDateString(),
        tripRequest: req,
        tripData,
        boardItems: itemsToSave,
        activeDestination: req.destination,
        dates,
      };
      setLocalJournals((prev) => {
        const filtered = prev.filter((item) => item.title !== entry.title);
        const next = [entry, ...filtered].slice(0, 8);
        try {
          localStorage.setItem(JOURNALS_KEY, JSON.stringify(next));
        } catch {
          // Ignore storage errors
        }
        return next;
      });
      syncRemoteJournal({
        title,
        nextDestination: req.destination,
        nextTripRequest: req,
        nextTripData: tripData,
        nextBoardItems: itemsToSave,
      });
    },
    [dates, syncRemoteJournal]
  );

  // Unified Heart toggle across Explore, Chat, PlaceDetailSheet, Itinerary, Bookings
  const handleToggleHeart = useCallback(
    (rawItem) => {
      if (!rawItem) return;
      const fallbackDest =
        activeDestination ||
        spreads[spreads.length - 1]?.destination ||
        activeTripRequest?.destination ||
        "";
      const normalized = normalizeBoardItem(rawItem, fallbackDest);
      if (!normalized) return;

      const normName = normalized.name.trim().toLowerCase();
      const existing = boardItems.find(
        (b) =>
          b.id === normalized.id ||
          String(b.name || b.title || "").trim().toLowerCase() === normName
      );

      let nextItems;
      if (existing) {
        nextItems = boardItems.filter((b) => b.id !== existing.id);
        if (accessToken) {
          deleteSavedPlace({ accessToken, place_key: existing.id }).catch(
            () => {}
          );
        }
      } else {
        // New hearts always land in Favourites (day: null) unless explicitly arranged on the board
        const itemToAdd = { ...normalized, day: null };
        nextItems = [...boardItems, itemToAdd];
        if (accessToken) {
          const safeKind = itemToAdd.kind === "stay" ? "stay" : "place";
          const placePayload = {
            id: itemToAdd.id,
            kind: safeKind,
            title: String(itemToAdd.title || itemToAdd.name || "Saved place").slice(0, 140),
            subtitle: String(itemToAdd.subtitle || "").slice(0, 180),
            neighborhood: String(itemToAdd.neighborhood || "").slice(0, 120),
            best_hour: String(itemToAdd.best_hour || itemToAdd.time || "").slice(0, 100),
            note: String(itemToAdd.note || "").slice(0, 420),
            accent: String(itemToAdd.accent || "#F4E7E4").slice(0, 32),
            estimated_price: itemToAdd.estimated_price || itemToAdd.price || null,
            trust_level:
              itemToAdd.trust_level === "VERIFIED" || itemToAdd.trust_level === "HANDOFF"
                ? itemToAdd.trust_level
                : "ESTIMATED",
            provider_url: itemToAdd.provider_url || null,
            subject: itemToAdd.subject || null,
            highlight: itemToAdd.highlight || null,
            photo_url: itemToAdd.photo_url || itemToAdd.photoUrl || null,
          };
          upsertSavedPlace({
            accessToken,
            place_key: itemToAdd.id,
            kind: safeKind,
            destination:
              fallbackDest || itemToAdd.neighborhood || itemToAdd.place || null,
            place: placePayload,
          }).catch(() => {});
        }
      }

      setBoardItems(nextItems);
      if (fallbackDest) {
        syncRemoteJournal({
          title: activeTripRequest?.destination
            ? `${activeTripRequest.destination} · ${activeTripRequest.number_of_days || 3} Days`
            : `${fallbackDest} Journal`,
          nextDestination: fallbackDest,
          nextBoardItems: nextItems,
        });
      }
    },
    [
      accessToken,
      activeDestination,
      activeTripRequest,
      boardItems,
      spreads,
      syncRemoteJournal,
    ]
  );

  // Itinerary Board direct updates (drag-and-drop, AskPanel drop, reorder)
  const handleUpdateBoardItems = useCallback(
    (nextRawItems) => {
      const fallbackDest =
        activeDestination ||
        spreads[spreads.length - 1]?.destination ||
        activeTripRequest?.destination ||
        "";
      const normalized = (nextRawItems || [])
        .map((item) => normalizeBoardItem(item, fallbackDest))
        .filter(Boolean);
      setBoardItems(normalized);
      if (fallbackDest) {
        syncRemoteJournal({
          title: activeTripRequest?.destination
            ? `${activeTripRequest.destination} · ${activeTripRequest.number_of_days || 3} Days`
            : `${fallbackDest} Journal`,
          nextDestination: fallbackDest,
          nextBoardItems: normalized,
        });
      }
    },
    [activeDestination, activeTripRequest, spreads, syncRemoteJournal]
  );

  const handleSelectDates = useCallback(
    (dateLabel) => {
      const nextDates = dateLabel || "";
      setDates(nextDates);
      if (activeDestination) {
        syncRemoteJournal({
          title: activeTripRequest?.destination
            ? `${activeTripRequest.destination} · ${activeTripRequest.number_of_days || 3} Days`
            : `${activeDestination} Journal`,
          nextDestination: activeDestination,
          nextDates,
        });
      }
    },
    [activeDestination, activeTripRequest, syncRemoteJournal]
  );

  const handleExplore = useCallback(
    async (query, { chatContext = null } = {}) => {
      if (
        !requireAuth(
          "Sign in to explore destinations and generate curated editorial spreads."
        )
      ) {
        return false;
      }

      setExploring(true);
      setExploreError("");
      setGeneralAnswer(null);
      try {
        const spread = await exploreDestination({
          query,
          chatContext,
          dates: dates || null,
          accessToken,
        });

        if (spread?.response_mode === "general_answer") {
          setGeneralAnswer({
            query,
            answer:
              spread.general_answer ||
              spread.lead ||
              spread.headline ||
              "Try asking about a destination, neighborhood, or travel vibe.",
            followUps: Array.isArray(spread.follow_ups)
              ? spread.follow_ups
              : [],
          });
          lastExploredChatCountRef.current = messages.filter(
            (m) => m.role === "user"
          ).length;
          return true;
        }

        const nextSpreads = [...spreads, spread];
        const nextDest = spread.destination || activeDestination;
        setSpreads(nextSpreads);
        if (nextDest) {
          setActiveDestination(nextDest);
        }
        lastExploredChatCountRef.current = messages.filter(
          (m) => m.role === "user"
        ).length;

        syncRemoteJournal({
          title: activeTripRequest?.destination
            ? `${activeTripRequest.destination} · ${activeTripRequest.number_of_days || 3} Days`
            : `${nextDest || "Travel"} Journal`,
          nextDestination: nextDest,
          nextSpreads,
        });
        return true;
      } catch (error) {
        if (await handleAuthError(error)) return false;
        setExploreError(error.message || "Could not load destination spread.");
        return false;
      } finally {
        setExploring(false);
      }
    },
    [
      accessToken,
      activeDestination,
      activeTripRequest,
      dates,
      handleAuthError,
      messages,
      requireAuth,
      spreads,
      syncRemoteJournal,
    ]
  );

  // Chat -> Explore auto-carryover when user switches to Explore after chatting
  useEffect(() => {
    if (activeMode !== "explore") return;
    if (!user || !accessToken || exploring) return;

    const userMessages = messages.filter((m) => m.role === "user");
    const userChatCount = userMessages.length;
    if (userChatCount === 0) return;

    const needsCarryover =
      spreads.length === 0 ||
      userChatCount > lastExploredChatCountRef.current;
    if (!needsCarryover) return;

    lastExploredChatCountRef.current = userChatCount;
    const chatContext = messages
      .slice(-8)
      .map((m) => `${m.role}: ${m.content}`);
    const lastUserText = userMessages[userMessages.length - 1]?.content || "";
    const carryoverQuery = activeDestination
      ? `Carry on from our chat about ${activeDestination}`
      : `Carry on from our chat: ${lastUserText.slice(0, 120)}`;

    handleExplore(carryoverQuery, { chatContext });
  }, [
    accessToken,
    activeDestination,
    activeMode,
    exploring,
    handleExplore,
    messages,
    spreads.length,
    user,
  ]);

  // Itinerary Board Agent (Make a plan / reshape / group by day)
  const handleRunBoardAgent = useCallback(
    async (prompt) => {
      if (
        !requireAuth(
          "Sign in to organize and reshape your Itinerary Board with Ghumo."
        )
      ) {
        return null;
      }
      setBoardBusy(true);
      setBoardError("");
      try {
        const distinctDays = Array.from(
          new Set(boardItems.map((i) => i.day).filter(Boolean))
        ).length;
        const contextParts = [];
        if (activeDestination) {
          contextParts.push(`Destination: ${activeDestination}`);
        }
        if (dates) {
          contextParts.push(`Dates: ${dates}`);
        }
        if (explorePrompts.length) {
          contextParts.push(`Explored: ${explorePrompts.join(", ")}`);
        }
        if (messages.length) {
          const recentChat = messages
            .slice(-4)
            .map((m) => `${m.role}: ${m.content}`)
            .join(" | ");
          contextParts.push(`Recent chat: ${recentChat}`);
        }

        const result = await runItineraryBoardAgent({
          prompt,
          dates: dates || null,
          days: distinctDays || activeTripRequest?.number_of_days || null,
          context: contextParts.join("\n") || null,
          seed: activeDestination || null,
          items: boardItems,
          accessToken,
        });

        if (Array.isArray(result?.items)) {
          const normalized = result.items
            .map((item) => normalizeBoardItem(item, activeDestination))
            .filter(Boolean);
          setBoardItems(normalized);
          if (activeDestination) {
            syncRemoteJournal({
              title: activeTripRequest?.destination
                ? `${activeTripRequest.destination} · ${activeTripRequest.number_of_days || 3} Days`
                : `${activeDestination} Journal`,
              nextDestination: activeDestination,
              nextBoardItems: normalized,
            });
          }
        }
        return result;
      } catch (error) {
        if (await handleAuthError(error)) return null;
        setBoardError(error.message || "Could not update Itinerary Board.");
        return null;
      } finally {
        setBoardBusy(false);
      }
    },
    [
      accessToken,
      activeDestination,
      activeTripRequest,
      boardItems,
      dates,
      explorePrompts,
      handleAuthError,
      messages,
      requireAuth,
      syncRemoteJournal,
    ]
  );

  // Itinerary Ask Panel (open-ended travel questions while on the board)
  const handleAskBoard = useCallback(
    async (prompt) => {
      if (
        !requireAuth(
          "Sign in to ask Ghumo for recommendations on your Itinerary Board."
        )
      ) {
        return null;
      }
      setBoardError("");
      try {
        const result = await askPlannerBoard({
          prompt,
          place: activeDestination || null,
          dates: dates || null,
          saved: boardItems.map((i) => i.name || i.title).filter(Boolean),
          context: explorePrompts.length
            ? `Explored: ${explorePrompts.join(", ")}`
            : null,
          accessToken,
        });
        return result;
      } catch (error) {
        if (await handleAuthError(error)) return null;
        throw error;
      }
    },
    [
      accessToken,
      activeDestination,
      boardItems,
      dates,
      explorePrompts,
      handleAuthError,
      requireAuth,
    ]
  );

  const runLivePlan = useCallback(
    async (tripReq, { openBookingsAfter = false } = {}) => {
      setLiveStep("Starting workflow…");
      const planned = await planTripStream(tripReq, {
        onCheckpoint: (evt) => setLiveStep(evt.label || evt.node || ""),
        accessToken,
      });
      setActiveTripRequest(tripReq);
      setActiveTripData(planned);
      const planDest = tripReq?.destination || activeDestination || "";
      if (tripReq?.destination) {
        setActiveDestination(tripReq.destination);
      }
      const nextBoardItems = mergeTripPlanIntoBoard(
        boardItemsRef.current,
        planned,
        planDest,
        { replaceScheduled: true }
      );
      lastSyncedTripSigRef.current = getTripPlanSignature(planned, planDest);
      setBoardItems(nextBoardItems);
      setIntakeSpec(null);
      setIntakeAnswers({});
      setInitialSelections({
        flightId: planned?.booking_state?.selected_flight_id || null,
        stayId: planned?.booking_state?.selected_stay_id || null,
        transportId: planned?.booking_state?.selected_transport_id || null,
      });
      setSaveMessage("");
      snapshotCurrentJournal(tripReq, planned, nextBoardItems);
      if (openBookingsAfter) {
        navigate("/bookings");
      }
      return planned;
    },
    [accessToken, activeDestination, navigate, snapshotCurrentJournal]
  );

  const handleBuildFullPlanFromExplore = async (suggestedRequest) => {
    if (!suggestedRequest) return;
    if (
      !requireAuth(
        "Sign in to build a live day-by-day itinerary with flight, stay, and transit options."
      )
    ) {
      return;
    }

    setSendingChat(true);
    setExploreError("");
    try {
      await runLivePlan(suggestedRequest, { openBookingsAfter: true });
    } catch (error) {
      if (await handleAuthError(error)) return;
      setExploreError(error.message || "Unable to build trip itinerary.");
    } finally {
      setSendingChat(false);
      setLiveStep("");
    }
  };

  const handleBuildTripFromDetailItem = (item) => {
    if (!requireAuth("Sign in to build a trip around this place.")) {
      return;
    }
    const label = item.name || item.title || "this place";
    const latestSpread = spreads[spreads.length - 1];
    const req = latestSpread?.suggested_trip_request || {
      destination:
        activeDestination || item.place || item.neighborhood || "Kyoto",
      number_of_days: 4,
      travelers: 2,
      itinerary_type: "City Experiences",
      budget: getBudgetTierFromAmount(budgetAmount),
      budget_amount: budgetAmount,
      currency: detectBrowserCurrency(),
      preferences: [label],
      natural_language_query: `Plan a trip featuring ${label}`,
    };
    handleBuildFullPlanFromExplore({
      ...req,
      preferences: Array.from(new Set([...(req.preferences || []), label])).slice(
        0,
        6
      ),
    });
  };

  const handleSendChat = async (text) => {
    if (
      !requireAuth(
        "Sign in to chat with Ghumo and plan or edit your trip itinerary."
      )
    ) {
      return false;
    }

    setChatError("");
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setSendingChat(true);
    try {
      const hasPendingClarification = Boolean(
        messages[messages.length - 1]?.questions?.length
      );
      if (
        activeTripData &&
        activeTripRequest &&
        !intakeSpec?.missing_fields?.length &&
        !hasPendingClarification
      ) {
        setLiveStep("Reshaping itinerary…");
        const updated = await editTrip({
          trip_request: activeTripRequest,
          current_itinerary: activeTripData,
          message: text,
          accessToken,
        });
        setActiveTripData(updated);
        const reshapeDest = activeTripRequest.destination || activeDestination || "";
        const nextBoardItems = mergeTripPlanIntoBoard(
          boardItemsRef.current,
          updated,
          reshapeDest,
          { replaceScheduled: true }
        );
        lastSyncedTripSigRef.current = getTripPlanSignature(updated, reshapeDest);
        setBoardItems(nextBoardItems);
        snapshotCurrentJournal(activeTripRequest, updated, nextBoardItems);
        setMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content:
              updated.agent_summary ||
              `Updated your ${activeTripRequest.destination} itinerary based on your note.`,
            tripData: updated,
          },
        ]);
        return true;
      }

      setLastPrompt(text);
      const intake = await analyzeTripIntake({
        prompt: text,
        current_spec: intakeSpec,
        answers: intakeAnswers,
        user_currency: budgetCurrency,
        board_items: boardItems,
        dates: dates || null,
        explore_prompts: explorePrompts,
        active_destination: activeDestination || null,
        accessToken,
      });
      setIntakeSpec(intake.extracted_spec || null);
      if (intake.extracted_spec?.destination) {
        setActiveDestination(intake.extracted_spec.destination);
      }

      if (!intake.ready_to_plan || !intake.trip_request) {
        setMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content: intake.assistant_message,
            questions: intake.follow_up_questions || [],
          },
        ]);
        return true;
      }

      const planned = await runLivePlan(intake.trip_request);
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content:
            planned.agent_summary ||
            `Prepared your ${intake.trip_request.number_of_days}-day ${intake.trip_request.destination} plan with flights, stays, and transit compared side by side.`,
          tripData: planned,
        },
      ]);
      return true;
    } catch (error) {
      if (await handleAuthError(error)) return false;
      setChatError(error.message || "Failed to process message.");
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: `I hit a snag: ${error.message || "Unable to complete that request."}`,
        },
      ]);
      return true;
    } finally {
      setSendingChat(false);
      setLiveStep("");
    }
  };

  const handleAnswerClarification = async (answersOrField, maybeValue) => {
    if (!requireAuth("Sign in to continue answering trip preferences.")) {
      return;
    }
    const batch =
      typeof answersOrField === "object" && answersOrField !== null
        ? answersOrField
        : { [answersOrField]: maybeValue };
    const rawBudgetAnswer = batch.budget ?? batch.budget_amount ?? null;
    if (typeof rawBudgetAnswer === "string") {
      const numMatch = rawBudgetAnswer.replace(/,/g, "").match(/(\d+(?:\.\d+)?)/);
      if (numMatch) {
        const parsedLocal = Number(numMatch[1]);
        if (Number.isFinite(parsedLocal) && parsedLocal > 0) {
          const sliderCfg = getBudgetSliderConfig(budgetCurrency, {
            liveCurrency: activeTripData?.cost_breakdown?.currency || null,
            liveFxRate: activeTripData?.cost_breakdown?.fx_rate_from_usd || null,
          });
          const clampedLocal = Math.max(
            sliderCfg.min,
            Math.min(sliderCfg.max, parsedLocal)
          );
          setBudgetAmount(sliderValueToUsd(clampedLocal, sliderCfg));
        }
      }
    }
    const nextAnswers = { ...intakeAnswers, ...batch };
    setIntakeAnswers(nextAnswers);
    setChatError("");
    const summaryText = Object.values(batch).join(" · ");
    setMessages((prev) => [...prev, { role: "user", content: summaryText }]);
    setSendingChat(true);
    try {
      const intake = await analyzeTripIntake({
        prompt: lastPrompt || summaryText,
        current_spec: intakeSpec,
        answers: nextAnswers,
        user_currency: budgetCurrency,
        board_items: boardItems,
        dates: dates || null,
        explore_prompts: explorePrompts,
        active_destination: activeDestination || null,
        accessToken,
      });
      setIntakeSpec(intake.extracted_spec || null);
      if (intake.extracted_spec?.destination) {
        setActiveDestination(intake.extracted_spec.destination);
      }

      if (!intake.ready_to_plan || !intake.trip_request) {
        setMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content: intake.assistant_message,
            questions: intake.follow_up_questions || [],
          },
        ]);
        return;
      }

      const planned = await runLivePlan(intake.trip_request);
      setIntakeAnswers({});
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content:
            planned.agent_summary ||
            `Here is your ${intake.trip_request.number_of_days}-day ${intake.trip_request.destination} dispatch.`,
          tripData: planned,
        },
      ]);
    } catch (error) {
      if (await handleAuthError(error)) return;
      setChatError(error.message || "Could not update trip details.");
    } finally {
      setSendingChat(false);
      setLiveStep("");
    }
  };

  const handleBudgetChange = useCallback(
    (nextUsdAmount) => {
      const numericUsd = Math.max(
        100,
        Math.min(12000, Number(nextUsdAmount) || DEFAULT_BUDGET_USD)
      );
      setBudgetAmount(numericUsd);
      const tier = getBudgetTierFromAmount(numericUsd);
      const sliderCfg = getBudgetSliderConfig(budgetCurrency, {
        liveCurrency: activeTripData?.cost_breakdown?.currency || null,
        liveFxRate: activeTripData?.cost_breakdown?.fx_rate_from_usd || null,
      });
      const localAmount = usdToSliderValue(numericUsd, sliderCfg);
      setActiveTripRequest((prev) =>
        prev
          ? {
              ...prev,
              budget: tier,
              budget_amount: localAmount,
              currency: budgetCurrency,
            }
          : prev
      );
    },
    [
      activeTripData?.cost_breakdown?.currency,
      activeTripData?.cost_breakdown?.fx_rate_from_usd,
      budgetCurrency,
    ]
  );

  const handleBudgetCurrencyChange = useCallback(
    (nextCurrency) => {
      const code = String(nextCurrency || "USD").toUpperCase();
      setBudgetCurrency(code);
      const sliderCfg = getBudgetSliderConfig(code, {
        liveCurrency: activeTripData?.cost_breakdown?.currency || null,
        liveFxRate: activeTripData?.cost_breakdown?.fx_rate_from_usd || null,
      });
      const localAmount = usdToSliderValue(budgetAmount, sliderCfg);
      setActiveTripRequest((prev) =>
        prev
          ? {
              ...prev,
              currency: code,
              budget_amount: localAmount,
            }
          : prev
      );
    },
    [
      activeTripData?.cost_breakdown?.currency,
      activeTripData?.cost_breakdown?.fx_rate_from_usd,
      budgetAmount,
    ]
  );

  const handleSelectOptions = async ({
    selected_flight_id = null,
    selected_stay_id = null,
    selected_transport_id = null,
  }) => {
    if (!activeTripRequest || !activeTripData || updatingOptions) return;
    if (!requireAuth("Sign in to update travel selections.")) return;
    setUpdatingOptions(true);
    setBookingsError("");
    try {
      const updated = await selectTripOptions({
        trip_request: activeTripRequest,
        current_itinerary: activeTripData,
        selected_flight_id,
        selected_stay_id,
        selected_transport_id,
        accessToken,
      });
      setActiveTripData(updated);
      snapshotCurrentJournal(activeTripRequest, updated);
    } catch (error) {
      if (await handleAuthError(error)) return;
      setBookingsError(error.message || "Could not update selected option.");
    } finally {
      setUpdatingOptions(false);
    }
  };

  const handleApproveBooking = async ({
    approved,
    approval_notes,
    idempotency_key = null,
    thread_id = null,
  }) => {
    if (!activeTripRequest || !activeTripData || approvingBooking) return;
    if (!requireAuth("Sign in to approve bookings.")) return;
    setApprovingBooking(true);
    setBookingsError("");
    try {
      const updated = await approveTripBooking({
        trip_request: activeTripRequest,
        current_itinerary: activeTripData,
        approved,
        approval_notes,
        idempotency_key,
        thread_id:
          thread_id || activeTripData?.booking_state?.thread_id || null,
        accessToken,
      });
      setActiveTripData(updated);
      snapshotCurrentJournal(activeTripRequest, updated);
    } catch (error) {
      if (await handleAuthError(error)) return;
      setBookingsError(error.message || "Could not update booking approval.");
    } finally {
      setApprovingBooking(false);
    }
  };

  const handleSubmitFeedback = async ({ rating, reason_tags, comment }) => {
    if (!activeTripRequest || !activeTripData) return null;
    if (!requireAuth("Sign in to submit trip feedback.")) return null;
    const bookingState = activeTripData.booking_state;
    try {
      return await submitTripFeedback({
        thread_id: bookingState?.thread_id || null,
        destination: activeTripRequest.destination,
        rating,
        reason_tags,
        comment,
        overrode_flight: Boolean(
          initialSelections?.flightId &&
            bookingState?.selected_flight_id &&
            bookingState.selected_flight_id !== initialSelections.flightId
        ),
        overrode_stay: Boolean(
          initialSelections?.stayId &&
            bookingState?.selected_stay_id &&
            bookingState.selected_stay_id !== initialSelections.stayId
        ),
        overrode_transport: Boolean(
          initialSelections?.transportId &&
            bookingState?.selected_transport_id &&
            bookingState.selected_transport_id !== initialSelections.transportId
        ),
        approved_booking:
          typeof bookingState?.approved_by_user === "boolean"
            ? bookingState.approved_by_user
            : null,
        accessToken,
      });
    } catch (error) {
      await handleAuthError(error);
      return null;
    }
  };

  const handleReshapeBookingPlan = async (message) => {
    if (!activeTripRequest || !activeTripData || reshaping) return false;
    if (!requireAuth("Sign in to reshape your booking plan.")) return false;
    setReshaping(true);
    setBookingsError("");
    try {
      const updated = await editTrip({
        trip_request: activeTripRequest,
        current_itinerary: activeTripData,
        message,
        accessToken,
      });
      setActiveTripData(updated);
      const reshapeDest = activeTripRequest.destination || activeDestination || "";
      const nextBoardItems = mergeTripPlanIntoBoard(
        boardItemsRef.current,
        updated,
        reshapeDest,
        { replaceScheduled: true }
      );
      lastSyncedTripSigRef.current = getTripPlanSignature(updated, reshapeDest);
      setBoardItems(nextBoardItems);
      snapshotCurrentJournal(activeTripRequest, updated, nextBoardItems);
      setMessages((prev) => [
        ...prev,
        { role: "user", content: message },
        {
          role: "assistant",
          content: updated.agent_summary || "Reshaped your itinerary.",
          tripData: updated,
        },
      ]);
      return true;
    } catch (error) {
      if (await handleAuthError(error)) return false;
      setBookingsError(error.message || "Could not reshape itinerary.");
      return false;
    } finally {
      setReshaping(false);
    }
  };

  const handleSaveTrip = async () => {
    if (!activeTripRequest || !activeTripData) return;
    if (!requireAuth("Sign in to save this itinerary to your Ghumo account.")) {
      return;
    }
    setSavingTrip(true);
    setBookingsError("");
    setSaveMessage("");
    try {
      await saveItinerary({
        accessToken,
        trip_request: activeTripRequest,
        current_itinerary: activeTripData,
        client_request_id: `planner-${Date.now()}`,
        messages: messages.map((m) => ({
          role: m.role,
          content: m.content,
        })),
        title: `${activeTripRequest.destination} · ${activeTripRequest.number_of_days} Days`,
      });
      setSaveMessage("Saved ✓");
    } catch (error) {
      if (await handleAuthError(error)) return;
      setBookingsError(error.message || "Failed to save itinerary.");
    } finally {
      setSavingTrip(false);
    }
  };

  const handleNewJournal = () => {
    setSpreads([]);
    setBoardItems([]);
    setActiveDestination("");
    setDates("");
    setGeneralAnswer(null);
    setMessages([]);
    setIntakeSpec(null);
    setIntakeAnswers({});
    setLastPrompt("");
    setActiveJournalId(null);
    setActiveTripRequest(null);
    setActiveTripData(null);
    setExploreError("");
    setChatError("");
    setBoardError("");
    setBookingsError("");
    setSaveMessage("");
    setJournalsOpen(false);
    lastExploredChatCountRef.current = 0;
    lastSyncedTripSigRef.current = "";
    sessionStorage.removeItem(SESSION_KEY);
    sessionStorage.removeItem(LEGACY_SESSION_KEY);
    navigate("/");
  };

  const handleRestoreRemoteJournal = async (journalSummary) => {
    if (!accessToken) return;
    try {
      const detail = await getPlannerJournal(accessToken, journalSummary.id);
      if (!detail) return;
      setActiveJournalId(detail.id);
      setSpreads(detail.spreads || []);
      setMessages(detail.messages || []);
      setActiveDestination(
        detail.active_destination ||
          detail.trip_request?.destination ||
          detail.spreads?.[detail.spreads.length - 1]?.destination ||
          ""
      );
      setDates(detail.dates || "");
      if (Array.isArray(detail.board_items)) {
        setBoardItems(
          detail.board_items
            .map((item) =>
              normalizeBoardItem(item, detail.active_destination || "")
            )
            .filter(Boolean)
        );
      }
      setActiveTripRequest(detail.trip_request || null);
      setActiveTripData(detail.trip_data || null);
      lastSyncedTripSigRef.current = "";
      lastExploredChatCountRef.current = (detail.messages || []).filter(
        (m) => m.role === "user"
      ).length;
      setJournalsOpen(false);
      navigate(
        detail.board_items?.length
          ? "/itinerary"
          : detail.trip_data
            ? "/bookings"
            : "/"
      );
    } catch {
      setJournalsOpen(false);
    }
  };

  const handleRestoreJournal = (journal) => {
    setActiveTripRequest(journal.tripRequest || null);
    setActiveTripData(journal.tripData || null);
    lastSyncedTripSigRef.current = "";
    setActiveDestination(
      journal.activeDestination || journal.tripRequest?.destination || ""
    );
    setDates(journal.dates || "");
    const items = journal.boardItems || journal.heartedItems || [];
    setBoardItems(
      items
        .map((item) =>
          normalizeBoardItem(item, journal.tripRequest?.destination || "")
        )
        .filter(Boolean)
    );
    setJournalsOpen(false);
    navigate(journal.tripData ? "/bookings" : "/itinerary");
  };

  const itineraryBadgeCount = boardItems.length;

  const mainClassName = [
    "planner-main",
    activeMode === "explore" && spreads.length > 0 ? "is-explore-strip" : "",
    activeMode === "itinerary" ? "is-itinerary-board" : "",
    activeMode === "bookings" ? "is-bookings-full" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="planner-shell">
      <header className="planner-topbar">
        <div className="planner-topbar-left">
          <Link to="/" className="planner-brand-pill" aria-label="Ghumo Home">
            <GhumoMark size={26} />
            <span>Ghumo</span>
          </Link>
          {activeDestination ? (
            <span className="planner-dest-pill planner-desktop-only">
              {activeDestination}
              {dates ? ` · ${dates}` : ""}
            </span>
          ) : null}
        </div>

        <div className="planner-topbar-center">
          <nav className="planner-tab-pill" aria-label="Planner workspace tabs">
            <button
              type="button"
              data-nav-tab="explore"
              className={`planner-tab-btn ${activeMode === "explore" ? "active" : ""}`}
              onClick={() => navigate("/")}
            >
              Explore
            </button>
            <button
              type="button"
              data-nav-tab="chat"
              className={`planner-tab-btn ${activeMode === "chat" ? "active" : ""}`}
              onClick={() => navigate("/chat")}
            >
              Chat
            </button>
            <button
              type="button"
              data-nav-tab="itinerary"
              className={`planner-tab-btn ${activeMode === "itinerary" ? "active" : ""}`}
              onClick={() => navigate("/itinerary")}
            >
              <span>Itinerary</span>
              {itineraryBadgeCount > 0 ? (
                <span className="planner-tab-badge">{itineraryBadgeCount}</span>
              ) : null}
            </button>
            <button
              type="button"
              data-nav-tab="bookings"
              className={`planner-tab-btn ${activeMode === "bookings" ? "active" : ""}`}
              onClick={() => navigate("/bookings")}
            >
              <span>Bookings</span>
              {activeTripData ? (
                <span
                  className="planner-tab-ready-dot"
                  aria-label="Booking plan ready"
                />
              ) : null}
            </button>
          </nav>
        </div>

        <div className="planner-topbar-right">
          {user ? (
            <>
              <Link
                to="/saved-trips"
                className="planner-ghost-link planner-desktop-only"
              >
                {user.email?.split("@")[0] || "Saved Trips"}
              </Link>
              <button
                type="button"
                className="planner-ghost-link"
                onClick={() => signOut()}
              >
                Sign out
              </button>
            </>
          ) : (
            <>
              <Link
                to="/saved-trips"
                className="planner-ghost-link planner-desktop-only"
              >
                Saved Trips
              </Link>
              <button
                type="button"
                className="planner-signin-btn"
                onClick={() => {
                  setAuthModalCopy(DEFAULT_AUTH_COPY);
                  setAuthModalOpen(true);
                }}
              >
                Sign in
              </button>
            </>
          )}
        </div>
      </header>

      <aside className="planner-left-rail" aria-label="Journal controls">
        <button
          type="button"
          className="planner-rail-btn"
          title="Start new trip journal"
          aria-label="Start new trip journal"
          onClick={handleNewJournal}
        >
          <PlusIcon />
        </button>
        <button
          type="button"
          className={`planner-rail-btn ${journalsOpen ? "active" : ""}`}
          title="Recent trip journals"
          aria-label="Open trip journals history"
          onClick={() => setJournalsOpen((prev) => !prev)}
        >
          <ClockIcon size={16} />
        </button>
      </aside>

      {journalsOpen ? (
        <div
          className="planner-journals-popover"
          role="dialog"
          aria-label="Trip journals"
        >
          <div className="planner-popover-header">
            <h4>Journals</h4>
            <button
              type="button"
              className="planner-popover-close"
              onClick={() => setJournalsOpen(false)}
              aria-label="Close journals"
            >
              ×
            </button>
          </div>

          {remoteJournals.length > 0 ? (
            <>
              <div className="planner-journal-section-label">
                Synced Journals
              </div>
              {remoteJournals.map((journal) => (
                <button
                  key={journal.id}
                  type="button"
                  className="planner-journal-item"
                  onClick={() => handleRestoreRemoteJournal(journal)}
                >
                  <strong>{journal.title}</strong>
                  <span>
                    {journal.active_destination || "Journal"} ·{" "}
                    {new Date(journal.updated_at).toLocaleDateString()}
                  </span>
                </button>
              ))}
            </>
          ) : null}

          <div className="planner-journal-section-label">
            Recent Session Plans
          </div>
          {localJournals.length === 0 ? (
            <p
              style={{
                fontSize: "12.5px",
                color: "#888888",
                padding: "6px",
              }}
            >
              Generate a plan in Explore or Chat to revisit it here.
            </p>
          ) : (
            localJournals.map((journal) => (
              <button
                key={journal.id}
                type="button"
                className="planner-journal-item"
                onClick={() => handleRestoreJournal(journal)}
              >
                <strong>{journal.title}</strong>
                <span>Updated {journal.updatedAt}</span>
              </button>
            ))
          )}

          {remoteTrips.length > 0 ? (
            <>
              <div className="planner-journal-section-label">
                Saved in Account
              </div>
              {remoteTrips.map((trip) => (
                <button
                  key={trip.id}
                  type="button"
                  className="planner-journal-item"
                  onClick={() => {
                    setJournalsOpen(false);
                    navigate(`/saved-trips/${trip.id}`);
                  }}
                >
                  <strong>
                    {trip.title || trip.trip_request?.destination}
                  </strong>
                  <span>v{trip.current_version || 1} · Open saved folio</span>
                </button>
              ))}
            </>
          ) : null}
        </div>
      ) : null}

      <main className={mainClassName}>
        {activeMode === "explore" ? (
          <ExploreView
            ambientWeather={ambientWeather}
            spreads={spreads}
            exploring={exploring}
            exploreError={exploreError}
            generalAnswer={generalAnswer}
            onDismissGeneralAnswer={() => setGeneralAnswer(null)}
            activeDestination={activeDestination}
            dates={dates}
            boardItems={boardItems}
            heartedIds={heartedIds}
            isSignedIn={Boolean(user && accessToken)}
            isAuthenticated={Boolean(user && accessToken)}
            onExplore={handleExplore}
            onSelectDates={handleSelectDates}
            onToggleHeart={handleToggleHeart}
            onSelectDetail={setSelectedDetailItem}
            onOpenItinerary={() => navigate("/itinerary")}
            onBuildFullPlan={handleBuildFullPlanFromExplore}
            planningTrip={sendingChat}
          />
        ) : null}

        {activeMode === "chat" ? (
          <ChatView
            ambientWeather={ambientWeather}
            messages={messages}
            sending={sendingChat}
            liveStep={liveStep}
            chatError={chatError}
            activeTripData={activeTripData}
            activeTripRequest={activeTripRequest}
            activeDestination={activeDestination}
            dates={dates}
            budgetAmount={budgetAmount}
            budgetCurrency={budgetCurrency}
            onBudgetChange={handleBudgetChange}
            onBudgetCurrencyChange={handleBudgetCurrencyChange}
            boardItems={boardItems}
            heartedIds={heartedIds}
            isAuthenticated={Boolean(user && accessToken)}
            onSendMessage={handleSendChat}
            onAnswerClarification={handleAnswerClarification}
            onToggleHeart={handleToggleHeart}
            onOpenItinerary={() => navigate("/itinerary")}
            onOpenBookings={() => navigate("/bookings")}
            onOpenExplore={() => navigate("/")}
          />
        ) : null}

        {activeMode === "itinerary" ? (
          <ItineraryView
            items={boardItems}
            activeDestination={activeDestination}
            dates={dates}
            explorePrompts={explorePrompts}
            onUpdateItems={handleUpdateBoardItems}
            onToggleHeart={handleToggleHeart}
            onSelectDetail={setSelectedDetailItem}
            onRunBoardAgent={handleRunBoardAgent}
            onAskBoard={handleAskBoard}
            onOpenExplore={() => navigate("/")}
            onOpenBookings={() => navigate("/bookings")}
            isSignedIn={Boolean(user && accessToken)}
            busy={boardBusy}
            error={boardError}
          />
        ) : null}

        {activeMode === "bookings" ? (
          <BookingsView
            boardItems={boardItems}
            activeDestination={activeDestination}
            dates={dates}
            budgetAmount={budgetAmount}
            budgetCurrency={budgetCurrency}
            onBudgetChange={handleBudgetChange}
            onBudgetCurrencyChange={handleBudgetCurrencyChange}
            activeTripRequest={activeTripRequest}
            activeTripData={activeTripData}
            hubTab={hubTab}
            onHubTabChange={setHubTab}
            onToggleHeart={handleToggleHeart}
            onSelectDetail={setSelectedDetailItem}
            onOpenItinerary={() => navigate("/itinerary")}
            onSelectOptions={handleSelectOptions}
            onApproveBooking={handleApproveBooking}
            onSubmitFeedback={handleSubmitFeedback}
            onReshapePlan={handleReshapeBookingPlan}
            onSaveTrip={handleSaveTrip}
            onSwitchToExplore={() => navigate("/")}
            onSwitchToChat={() => navigate("/chat")}
            onSwitchToItinerary={() => navigate("/itinerary")}
            updatingOptions={updatingOptions}
            approvingBooking={approvingBooking}
            reshaping={reshaping}
            savingTrip={savingTrip}
            saveMessage={saveMessage}
            bookingsError={bookingsError}
            isAuthenticated={Boolean(user && accessToken)}
            isSignedIn={Boolean(user)}
          />
        ) : null}
      </main>

      <SavedIsland />

      <PlaceDetailSheet
        item={selectedDetailItem}
        isHearted={
          selectedDetailItem ? heartedIds.has(selectedDetailItem.id) : false
        }
        onToggleHeart={handleToggleHeart}
        onClose={() => setSelectedDetailItem(null)}
        onBuildTripFromItem={handleBuildTripFromDetailItem}
      />

      {authModalOpen && !user ? (
        <div
          className="planner-sheet-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="Sign in required"
          onClick={() => setAuthModalOpen(false)}
        >
          <div
            className="planner-sheet-modal planner-auth-sheet"
            onClick={(event) => event.stopPropagation()}
          >
            <button
              type="button"
              className="planner-sheet-close"
              onClick={() => setAuthModalOpen(false)}
              aria-label="Close sign in dialog"
            >
              ×
            </button>
            <AuthPrompt
              title="Sign in to continue"
              description={authModalCopy}
            />
          </div>
        </div>
      ) : null}
    </div>
  );
};

export default PlannerWorkspace;
