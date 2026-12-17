import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import AuthPrompt from "../AuthPrompt/index.jsx";
import BrandHeader from "../Common/BrandHeader/index.jsx";
import { ArrowRightIcon } from "../Common/Icons.jsx";
import SavedTripsSkeleton from "./SavedTripsSkeleton.jsx";
import { useAuth } from "../../context/AuthContext.jsx";
import {
  deleteSavedItinerary,
  listSavedItineraries,
  saveItinerary,
} from "../../utils/apiService.js";
import "./style.css";

const PENDING_SAVE_KEY = "pendingItinerarySave";
const PENDING_SAVE_LOCK_KEY = "pendingItinerarySaveInFlight";
const CARD_SWATCHES = ["#F7E7E4", "#E8EFF6", "#EAEFE7", "#F6EFE2"];

const createClientRequestId = () =>
  globalThis.crypto?.randomUUID?.() ??
  `save-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

const SavedTripsScreen = () => {
  const { accessToken, loading: authLoading, user } = useAuth();
  const userId = user?.id || null;
  const accessTokenRef = useRef(accessToken);
  accessTokenRef.current = accessToken;
  const navigate = useNavigate();
  const [trips, setTrips] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [deletingTripId, setDeletingTripId] = useState("");
  const [autoSaving, setAutoSaving] = useState(false);

  useEffect(() => {
    const autoSavePendingDraft = async () => {
      if (!accessToken) {
        return;
      }

      const pendingDraft = sessionStorage.getItem(PENDING_SAVE_KEY);
      if (!pendingDraft) {
        return;
      }

      if (sessionStorage.getItem(PENDING_SAVE_LOCK_KEY) === "true") {
        return;
      }

      setAutoSaving(true);
      setError("");
      sessionStorage.setItem(PENDING_SAVE_LOCK_KEY, "true");

      try {
        const parsedDraft = JSON.parse(pendingDraft);
        const normalizedDraft = parsedDraft.client_request_id
          ? parsedDraft
          : {
              ...parsedDraft,
              client_request_id: createClientRequestId(),
            };
        if (!parsedDraft.client_request_id) {
          sessionStorage.setItem(PENDING_SAVE_KEY, JSON.stringify(normalizedDraft));
        }
        const response = await saveItinerary({
          accessToken,
          ...normalizedDraft,
        });
        sessionStorage.removeItem(PENDING_SAVE_KEY);
        sessionStorage.removeItem(PENDING_SAVE_LOCK_KEY);
        navigate(`/saved-trips/${response.id}`, { replace: true });
      } catch (requestError) {
        setError(`Failed to auto-save itinerary. ${requestError.message}`);
        sessionStorage.removeItem(PENDING_SAVE_LOCK_KEY);
      } finally {
        setAutoSaving(false);
      }
    };

    autoSavePendingDraft();
  }, [accessToken, navigate]);

  useEffect(() => {
    const fetchTrips = async () => {
      const token = accessTokenRef.current;
      if (!userId || !token) {
        setTrips([]);
        return;
      }

      if (sessionStorage.getItem(PENDING_SAVE_KEY)) {
        return;
      }

      setLoading(true);
      setError("");
      try {
        const response = await listSavedItineraries(token);
        setTrips(response || []);
      } catch (requestError) {
        setError(requestError.message);
      } finally {
        setLoading(false);
      }
    };

    fetchTrips();
  }, [userId]);

  const handleDelete = async (event, itineraryId) => {
    event.preventDefault();
    event.stopPropagation();
    if (!accessToken || deletingTripId) {
      return;
    }

    setDeletingTripId(itineraryId);
    setError("");
    try {
      await deleteSavedItinerary({
        accessToken,
        itineraryId,
      });
      setTrips((currentTrips) =>
        currentTrips.filter((trip) => trip.id !== itineraryId)
      );
      navigate("/saved-trips");
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setDeletingTripId("");
    }
  };

  if (user && (authLoading || loading || autoSaving)) {
    return <SavedTripsSkeleton />;
  }

  return (
    <div className="saved-trips-screen">
      <BrandHeader />

      <main className="saved-main">
        {!user ? (
          <div className="saved-auth-card">
            <AuthPrompt
              title="Sign in to view saved itineraries"
              description="Your saved routes, version history, and chat edits stay linked to your account across devices."
            />
          </div>
        ) : (
          <>
            <div className="saved-hero-row">
              <div>
                <p className="saved-account-eyebrow">
                  <span className="saved-coral-dot" aria-hidden="true" />
                  <span>{user.email || "Signed in"}</span>
                </p>
                <h1 className="saved-title">Saved itineraries</h1>
                <p className="saved-subtitle">
                  Reopen any trip to continue refining stops, compare updated
                  bookings, or restore an earlier version.
                </p>
              </div>
              <Link to="/" className="saved-new-btn">
                <span>New Trip</span>
                <ArrowRightIcon size={15} />
              </Link>
            </div>

            {error ? <div className="saved-error-banner">{error}</div> : null}

            {!loading &&
            !authLoading &&
            !autoSaving &&
            !error &&
            trips.length === 0 ? (
              <div className="saved-empty-state">
                <h2>No saved trips yet</h2>
                <p>
                  Explore a destination or ask Ghumo in Chat, then save your
                  itinerary to keep every version here.
                </p>
                <div className="saved-empty-actions">
                  <Link to="/" className="saved-dark-pill">
                    <span>Browse Explore</span>
                    <ArrowRightIcon size={14} />
                  </Link>
                  <Link to="/chat" className="saved-subtle-pill">
                    Start a Chat
                  </Link>
                </div>
              </div>
            ) : null}

            {trips.length > 0 ? (
              <div className="saved-grid">
                {trips.map((trip, index) => (
                  <article className="saved-card" key={trip.id}>
                    <Link
                      className="saved-card-body"
                      to={`/saved-trips/${trip.id}`}
                    >
                      <div className="saved-card-head">
                        <span
                          className="saved-card-swatch"
                          style={{
                            background:
                              CARD_SWATCHES[index % CARD_SWATCHES.length],
                          }}
                          aria-hidden="true"
                        />
                        <span className="saved-version-pill">
                          v{trip.current_version}
                        </span>
                      </div>

                      <h2 className="saved-card-title">{trip.title}</h2>
                      <p className="saved-card-summary">
                        {trip.summary || `${trip.destination} getaway`}
                      </p>

                      <div className="saved-card-pills">
                        <span className="saved-meta-pill">
                          {trip.destination}
                        </span>
                        <span className="saved-meta-pill tabular">
                          {trip.number_of_days} days
                        </span>
                        <span className="saved-meta-pill">{trip.budget}</span>
                      </div>
                    </Link>

                    <div className="saved-card-footer">
                      <Link
                        to={`/saved-trips/${trip.id}`}
                        className="saved-open-link"
                      >
                        <span>Open folio</span>
                        <ArrowRightIcon size={13} />
                      </Link>
                      <button
                        className="saved-delete-btn"
                        disabled={deletingTripId === trip.id}
                        onClick={(event) => handleDelete(event, trip.id)}
                        type="button"
                      >
                        {deletingTripId === trip.id ? "Deleting…" : "Delete"}
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            ) : null}
          </>
        )}
      </main>
    </div>
  );
};

export default SavedTripsScreen;
