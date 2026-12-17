import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "../../context/AuthContext.jsx";
import { detectBrowserCurrency } from "../../utils/currency.js";
import {
  analyzeTripIntake,
  approveTripBooking,
  deleteSavedPlace,
  editTrip,
  exploreDestination,
  fetchAmbientWeather,
  getPlannerJournal,
  listPlannerJournals,
  listSavedItineraries,
  listSavedPlaces,
  planTripStream,
  saveItinerary,
  selectTripOptions,
  submitTripFeedback,
  upsertPlannerJournal,
  upsertSavedPlace,
} from "../../utils/apiService.js";
import AuthPrompt from "../AuthPrompt/index.jsx";
import { ClockIcon, GhumoMark } from "../Common/Icons.jsx";
import ChatView from "./ChatView.jsx";
import ExploreView from "./ExploreView.jsx";
import ItineraryView from "./ItineraryView.jsx";
import PlaceDetailSheet from "./PlaceDetailSheet.jsx";
import "./style.css";

const SESSION_KEY = "ghumo_planner_workspace_v1";
const JOURNALS_KEY = "ghumo_planner_journals_v1";

const PlusIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
    <path d="M12 5v14M5 12h14" />
  </svg>
);

const loadSessionState = () => {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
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
  const { accessToken, loading: authLoading, signOut, user } = useAuth();

  const initialSession = useMemo(() => loadSessionState(), []);
  const [ambientWeather, setAmbientWeather] = useState(null);
  const [spreads, setSpreads] = useState(initialSession.spreads || []);
  const [heartedItems, setHeartedItems] = useState(
    initialSession.heartedItems || []
  );
  const [messages, setMessages] = useState(initialSession.messages || []);
  const [intakeSpec, setIntakeSpec] = useState(initialSession.intakeSpec || null);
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
  const [updatingOptions, setUpdatingOptions] = useState(false);
  const [approvingBooking, setApprovingBooking] = useState(false);
  const [reshaping, setReshaping] = useState(false);
  const [savingTrip, setSavingTrip] = useState(false);
  const [saveMessage, setSaveMessage] = useState("");
  const [itineraryError, setItineraryError] = useState("");

  const activeMode =
    location.pathname.startsWith("/itinerary") ||
    location.pathname.includes("/planner/itinerary")
      ? "itinerary"
      : location.pathname.startsWith("/chat") ||
          location.pathname === "/planner" ||
          location.pathname === "/planner/"
        ? "chat"
        : "explore";

  const heartedIds = useMemo(
    () => new Set(heartedItems.map((item) => item.id)),
    [heartedItems]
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
        await signOut().catch(() => {});
        setAuthModalCopy("Your session expired. Sign in again to send requests.");
        setAuthModalOpen(true);
        return true;
      }
      return false;
    },
    [signOut]
  );

  // Persist workspace across tab switches & reloads
  useEffect(() => {
    try {
      sessionStorage.setItem(
        SESSION_KEY,
        JSON.stringify({
          spreads: spreads.slice(0, 6),
          heartedItems,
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
    heartedItems,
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
          const perm = await navigator.permissions.query({ name: "geolocation" });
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

  // Load saved Supabase trips, journals, and hearted places when signed in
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
          .map((item) => item.place)
          .filter(Boolean);
        setHeartedItems((prev) => {
          const seen = new Set(remotePlaces.map((p) => p.id));
          const merged = [...remotePlaces];
          for (const localItem of prev) {
            if (!seen.has(localItem.id)) {
              merged.push(localItem);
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
      activeDestination = null,
      nextSpreads = spreads,
      nextMessages = messages,
      nextTripRequest = activeTripRequest,
      nextTripData = activeTripData,
    }) => {
      if (!accessToken || !title) return;
      try {
        const saved = await upsertPlannerJournal({
          accessToken,
          journal_id: activeJournalId,
          title,
          active_destination: activeDestination,
          spreads: nextSpreads.slice(0, 6),
          messages: nextMessages.slice(-24).map((m) => ({
            role: m.role,
            content: m.content,
          })),
          trip_request: nextTripRequest,
          trip_data: nextTripData,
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
            return [summary, ...prev.filter((j) => j.id !== saved.id)].slice(0, 10);
          });
        }
      } catch {
        // Non-blocking sync (graceful if planner_journals table not migrated yet)
      }
    },
    [
      accessToken,
      activeJournalId,
      activeTripData,
      activeTripRequest,
      messages,
      spreads,
    ]
  );

  const snapshotCurrentJournal = useCallback(
    (req, tripData) => {
      if (!req?.destination || !tripData) return;
      const title = `${req.destination} · ${req.number_of_days || 3} Days`;
      const entry = {
        id: `journal-${Date.now()}`,
        title,
        updatedAt: new Date().toLocaleDateString(),
        tripRequest: req,
        tripData,
        heartedItems,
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
        activeDestination: req.destination,
        nextTripRequest: req,
        nextTripData: tripData,
      });
    },
    [heartedItems, syncRemoteJournal]
  );

  const handleToggleHeart = (item) => {
    const exists = heartedItems.some((existing) => existing.id === item.id);
    setHeartedItems((prev) =>
      exists
        ? prev.filter((existing) => existing.id !== item.id)
        : [...prev, item]
    );
    if (accessToken) {
      if (exists) {
        deleteSavedPlace({ accessToken, place_key: item.id }).catch(() => {});
      } else {
        upsertSavedPlace({
          accessToken,
          place_key: item.id,
          kind: item.kind || "place",
          destination:
            spreads[0]?.destination ||
            activeTripRequest?.destination ||
            item.neighborhood ||
            null,
          place: item,
        }).catch(() => {});
      }
    }
  };

  const handleExplore = async (query) => {
    if (
      !requireAuth(
        "Sign in to explore destinations and generate curated editorial spreads."
      )
    ) {
      return false;
    }

    setExploring(true);
    setExploreError("");
    try {
      const spread = await exploreDestination({ query, accessToken });
      const nextSpreads = [spread, ...spreads];
      setSpreads(nextSpreads);
      syncRemoteJournal({
        title:
          activeTripRequest?.destination
            ? `${activeTripRequest.destination} · ${activeTripRequest.number_of_days || 3} Days`
            : `${spread.destination} Journal`,
        activeDestination: spread.destination,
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
  };

  const runLivePlan = useCallback(
    async (tripReq, { openItineraryAfter = false } = {}) => {
      setLiveStep("Starting workflow…");
      const planned = await planTripStream(tripReq, {
        onCheckpoint: (evt) => setLiveStep(evt.label || evt.node || ""),
        accessToken,
      });
      setActiveTripRequest(tripReq);
      setActiveTripData(planned);
      setIntakeSpec(null);
      setIntakeAnswers({});
      setInitialSelections({
        flightId: planned?.booking_state?.selected_flight_id || null,
        stayId: planned?.booking_state?.selected_stay_id || null,
        transportId: planned?.booking_state?.selected_transport_id || null,
      });
      setSaveMessage("");
      snapshotCurrentJournal(tripReq, planned);
      if (openItineraryAfter) {
        navigate("/itinerary");
      }
      return planned;
    },
    [accessToken, navigate, snapshotCurrentJournal]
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
      await runLivePlan(suggestedRequest, { openItineraryAfter: true });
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
    const firstSpread = spreads[0];
    const req = firstSpread?.suggested_trip_request || {
      destination: item.neighborhood || "Kyoto",
      number_of_days: 4,
      travelers: 2,
      itinerary_type: "City Experiences",
      budget: "Medium",
      currency: detectBrowserCurrency(),
      preferences: [item.title],
      natural_language_query: `Plan a trip featuring ${item.title}`,
    };
    handleBuildFullPlanFromExplore({
      ...req,
      preferences: Array.from(new Set([...(req.preferences || []), item.title])).slice(0, 6),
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
        snapshotCurrentJournal(activeTripRequest, updated);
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
        accessToken,
      });
      setIntakeSpec(intake.extracted_spec || null);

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
        accessToken,
      });
      setIntakeSpec(intake.extracted_spec || null);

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

  const handleGenerateFromHearts = async () => {
    if (!heartedItems.length) return;
    if (!requireAuth("Sign in to generate a full plan from your saved places.")) {
      return;
    }
    setSendingChat(true);
    setItineraryError("");
    const seedSpread = spreads[0];
    const req = seedSpread?.suggested_trip_request || {
      destination: heartedItems[0]?.neighborhood || "Kyoto",
      number_of_days: Math.min(Math.max(heartedItems.length + 1, 3), 7),
      travelers: 2,
      itinerary_type: "City Experiences",
      budget: "Medium",
      currency: detectBrowserCurrency(),
      preferences: [],
      natural_language_query: "",
    };
    const mergedReq = {
      ...req,
      preferences: heartedItems.map((item) => item.title).slice(0, 8),
      natural_language_query: `Build a plan around: ${heartedItems
        .map((item) => item.title)
        .join(", ")}`,
    };
    try {
      await runLivePlan(mergedReq);
    } catch (error) {
      if (await handleAuthError(error)) return;
      setItineraryError(error.message || "Could not generate plan from saved items.");
    } finally {
      setSendingChat(false);
      setLiveStep("");
    }
  };

  const handleSelectOptions = async ({
    selected_flight_id = null,
    selected_stay_id = null,
    selected_transport_id = null,
  }) => {
    if (!activeTripRequest || !activeTripData || updatingOptions) return;
    if (!requireAuth("Sign in to update travel selections.")) return;
    setUpdatingOptions(true);
    setItineraryError("");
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
      setItineraryError(error.message || "Could not update selected option.");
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
    setItineraryError("");
    try {
      const updated = await approveTripBooking({
        trip_request: activeTripRequest,
        current_itinerary: activeTripData,
        approved,
        approval_notes,
        idempotency_key,
        thread_id: thread_id || activeTripData?.booking_state?.thread_id || null,
        accessToken,
      });
      setActiveTripData(updated);
      snapshotCurrentJournal(activeTripRequest, updated);
    } catch (error) {
      if (await handleAuthError(error)) return;
      setItineraryError(error.message || "Could not update booking approval.");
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

  const handleReshapeItinerary = async (message) => {
    if (!activeTripRequest || !activeTripData || reshaping) return false;
    if (!requireAuth("Sign in to reshape your itinerary.")) return false;
    setReshaping(true);
    setItineraryError("");
    try {
      const updated = await editTrip({
        trip_request: activeTripRequest,
        current_itinerary: activeTripData,
        message,
        accessToken,
      });
      setActiveTripData(updated);
      snapshotCurrentJournal(activeTripRequest, updated);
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
      setItineraryError(error.message || "Could not reshape itinerary.");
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
    setItineraryError("");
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
      setItineraryError(error.message || "Failed to save itinerary.");
    } finally {
      setSavingTrip(false);
    }
  };

  const handleNewJournal = () => {
    setSpreads([]);
    setHeartedItems([]);
    setMessages([]);
    setIntakeSpec(null);
    setIntakeAnswers({});
    setLastPrompt("");
    setActiveJournalId(null);
    setActiveTripRequest(null);
    setActiveTripData(null);
    setExploreError("");
    setChatError("");
    setItineraryError("");
    setSaveMessage("");
    setJournalsOpen(false);
    sessionStorage.removeItem(SESSION_KEY);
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
      setActiveTripRequest(detail.trip_request || null);
      setActiveTripData(detail.trip_data || null);
      setJournalsOpen(false);
      navigate(detail.trip_data ? "/itinerary" : "/");
    } catch {
      setJournalsOpen(false);
    }
  };

  const handleRestoreJournal = (journal) => {
    setActiveTripRequest(journal.tripRequest || null);
    setActiveTripData(journal.tripData || null);
    setHeartedItems(journal.heartedItems || []);
    setJournalsOpen(false);
    navigate("/itinerary");
  };

  const itineraryBadgeCount = heartedItems.length;

  return (
    <div className="planner-shell">
      <header className="planner-topbar">
        <div className="planner-topbar-left">
          <Link to="/" className="planner-brand-pill" aria-label="Ghumo Home">
            <GhumoMark size={26} />
            <span>Ghumo</span>
          </Link>
        </div>

        <div className="planner-topbar-center">
          <nav className="planner-tab-pill" aria-label="Planner workspace tabs">
            <button
              type="button"
              className={`planner-tab-btn ${activeMode === "explore" ? "active" : ""}`}
              onClick={() => navigate("/")}
            >
              Explore
            </button>
            <button
              type="button"
              className={`planner-tab-btn ${activeMode === "chat" ? "active" : ""}`}
              onClick={() => navigate("/chat")}
            >
              Chat
            </button>
            <button
              type="button"
              className={`planner-tab-btn ${activeMode === "itinerary" ? "active" : ""}`}
              onClick={() => navigate("/itinerary")}
            >
              <span>Itinerary</span>
              {itineraryBadgeCount > 0 ? (
                <span className="planner-tab-badge">{itineraryBadgeCount}</span>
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
        <div className="planner-journals-popover" role="dialog" aria-label="Trip journals">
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
              <div className="planner-journal-section-label">Synced Journals</div>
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

          <div className="planner-journal-section-label">Recent Session Plans</div>
          {localJournals.length === 0 ? (
            <p style={{ fontSize: "12.5px", color: "#888888", padding: "6px" }}>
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
              <div className="planner-journal-section-label">Saved in Account</div>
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
                  <strong>{trip.title || trip.trip_request?.destination}</strong>
                  <span>v{trip.current_version || 1} · Open saved folio</span>
                </button>
              ))}
            </>
          ) : null}
        </div>
      ) : null}

      <main
        className={`planner-main ${
          activeMode === "itinerary" && activeTripData ? "is-itinerary-full" : ""
        }`}
      >
        {activeMode === "explore" ? (
          <ExploreView
            ambientWeather={ambientWeather}
            spreads={spreads}
            exploring={exploring}
            exploreError={exploreError}
            heartedIds={heartedIds}
            isAuthenticated={Boolean(user && accessToken)}
            onExplore={handleExplore}
            onToggleHeart={handleToggleHeart}
            onSelectDetail={setSelectedDetailItem}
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
            isAuthenticated={Boolean(user && accessToken)}
            onSendMessage={handleSendChat}
            onAnswerClarification={handleAnswerClarification}
            onOpenItinerary={() => navigate("/itinerary")}
          />
        ) : null}

        {activeMode === "itinerary" ? (
          <ItineraryView
            heartedItems={heartedItems}
            activeTripRequest={activeTripRequest}
            activeTripData={activeTripData}
            hubTab={hubTab}
            onHubTabChange={setHubTab}
            onToggleHeart={handleToggleHeart}
            onSelectDetail={setSelectedDetailItem}
            onGenerateFromHearts={handleGenerateFromHearts}
            onSelectOptions={handleSelectOptions}
            onApproveBooking={handleApproveBooking}
            onSubmitFeedback={handleSubmitFeedback}
            onReshapePlan={handleReshapeItinerary}
            onSaveTrip={handleSaveTrip}
            onSwitchToExplore={() => navigate("/")}
            onSwitchToChat={() => navigate("/chat")}
            planningTrip={sendingChat}
            updatingOptions={updatingOptions}
            approvingBooking={approvingBooking}
            reshaping={reshaping}
            savingTrip={savingTrip}
            saveMessage={saveMessage}
            itineraryError={itineraryError}
            isAuthenticated={Boolean(user && accessToken)}
            isSignedIn={Boolean(user)}
          />
        ) : null}
      </main>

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
