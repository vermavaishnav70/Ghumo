import { detectBrowserCurrency } from "./currency.js";
import {
  getFreshAccessToken,
  refreshSupabaseSession,
} from "./supabaseClient.js";

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000"
)
  .trim()
  .replace(/\/+$/, "");

const API_FALLBACK_URL = (import.meta.env.VITE_API_FALLBACK_URL || "")
  .trim()
  .replace(/\/+$/, "");

const API_BACKENDS =
  API_FALLBACK_URL && API_FALLBACK_URL !== API_BASE_URL
    ? [API_BASE_URL, API_FALLBACK_URL]
    : [API_BASE_URL];

const fetchWithTimeout = async (url, options = {}, timeoutMs = 45000) => {
  if (!timeoutMs || timeoutMs <= 0 || typeof AbortController === "undefined") {
    return fetch(url, options);
  }
  const controller = new AbortController();
  const timerId = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timerId);
  }
};

const hasBearerAuthHeader = (headers) => {
  if (!headers) return false;
  const authValue =
    headers.Authorization || headers.authorization || "";
  return typeof authValue === "string" && authValue.startsWith("Bearer ");
};

const withBearerToken = (options, token) => {
  if (!token) return options;
  const nextHeaders = { ...(options.headers || {}) };
  delete nextHeaders.authorization;
  nextHeaders.Authorization = `Bearer ${token}`;
  return {
    ...options,
    headers: nextHeaders,
  };
};

/**
 * Try primary backend (Railway) first on every request.
 * Fail over to fallback backend (Render) only on network errors, timeouts, or 5xx responses.
 * For authenticated requests, proactively ensure a fresh Supabase JWT and retry once on 401
 * after a deduplicated session refresh.
 */
const apiFetch = async (path, options = {}, { timeoutMs = 45000 } = {}) => {
  const isAuthRequest = hasBearerAuthHeader(options.headers);
  let requestOptions = options;
  if (isAuthRequest) {
    const currentBearer = (
      options.headers.Authorization ||
      options.headers.authorization ||
      ""
    ).slice(7);
    const freshToken = await getFreshAccessToken(currentBearer);
    if (freshToken && freshToken !== currentBearer) {
      requestOptions = withBearerToken(options, freshToken);
    }
  }

  let lastError = null;
  for (let i = 0; i < API_BACKENDS.length; i += 1) {
    const base = API_BACKENDS[i];
    const hasFallback = i < API_BACKENDS.length - 1;
    try {
      let response = await fetchWithTimeout(
        `${base}${path}`,
        requestOptions,
        timeoutMs
      );
      if (response.status === 401 && isAuthRequest) {
        const refreshed = await refreshSupabaseSession();
        if (refreshed?.access_token) {
          requestOptions = withBearerToken(
            requestOptions,
            refreshed.access_token
          );
          response = await fetchWithTimeout(
            `${base}${path}`,
            requestOptions,
            timeoutMs
          );
        }
      }
      if (response.status >= 500 && hasFallback) {
        console.warn(
          `[apiFetch] Primary backend ${base} returned ${response.status}; failing over to fallback.`
        );
        continue;
      }
      return response;
    } catch (error) {
      lastError = error;
      if (hasFallback) {
        console.warn(
          `[apiFetch] Primary backend ${base} failed (${error?.message || "network error"}); failing over to fallback.`
        );
        continue;
      }
      throw error;
    }
  }
  throw lastError || new Error("All backend deployments are unreachable.");
};

const normalizeApiError = async (response) => {
  try {
    const payload = await response.json();
    return payload.error || payload.detail || `Request failed: ${response.status}`;
  } catch (error) {
    return `Request failed: ${response.status}`;
  }
};

const createApiError = async (response) => {
  const error = new Error(await normalizeApiError(response));
  error.status = response.status;
  return error;
};

const getAuthHeaders = (accessToken) => {
  if (!accessToken) {
    return {};
  }

  return {
    Authorization: `Bearer ${accessToken}`,
  };
};

export const analyzeTripIntake = async ({
  prompt,
  current_spec = null,
  answers = {},
  user_currency = null,
  board_items = null,
  dates = null,
  explore_prompts = null,
  active_destination = null,
  accessToken = null,
}) => {
  const body = {
    prompt,
    current_spec,
    answers,
    user_currency: user_currency || detectBrowserCurrency(),
  };
  if (Array.isArray(board_items) && board_items.length > 0) {
    body.board_items = board_items;
  }
  if (dates) {
    body.dates = dates;
  }
  if (Array.isArray(explore_prompts) && explore_prompts.length > 0) {
    body.explore_prompts = explore_prompts;
  }
  if (active_destination) {
    body.active_destination = active_destination;
  }

  const response = await apiFetch(`/api/trips/intake`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify(body),
  });

  if (!response.ok) {
    throw await createApiError(response);
  }

  const payload = await response.json();
  return payload.data;
};

export const planTrip = async ({
  destination,
  origin = null,
  number_of_days,
  trip_start,
  travelers = 1,
  itinerary_type,
  budget,
  budget_amount = null,
  currency = null,
  preferences = [],
  natural_language_query = null,
  accessToken = null,
}) => {
  const response = await apiFetch(`/api/trips/plan`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      destination,
      origin: origin || null,
      number_of_days: Number(number_of_days) || 3,
      trip_start: trip_start || null,
      travelers: Number(travelers) || 1,
      itinerary_type: itinerary_type || "City Experiences",
      budget,
      budget_amount: budget_amount ? Number(budget_amount) : null,
      currency: currency || detectBrowserCurrency(),
      preferences: Array.isArray(preferences) ? preferences : [],
      natural_language_query: natural_language_query || null,
    }),
  });

  if (!response.ok) {
    throw await createApiError(response);
  }

  const payload = await response.json();
  return payload.data;
};

export const planTripStream = async (
  tripParams,
  { onCheckpoint, accessToken = null } = {}
) => {
  const token = accessToken || tripParams?.accessToken || null;
  const body = JSON.stringify({
    destination: tripParams.destination,
    origin: tripParams.origin || null,
    number_of_days: Number(tripParams.number_of_days) || 3,
    trip_start: tripParams.trip_start || null,
    travelers: Number(tripParams.travelers) || 1,
    itinerary_type: tripParams.itinerary_type || "City Experiences",
    budget: tripParams.budget,
    budget_amount: tripParams.budget_amount
      ? Number(tripParams.budget_amount)
      : null,
    currency: tripParams.currency || detectBrowserCurrency(),
    preferences: Array.isArray(tripParams.preferences)
      ? tripParams.preferences
      : [],
    natural_language_query: tripParams.natural_language_query || null,
  });

  const response = await apiFetch(`/api/trips/plan/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(token),
    },
    body,
  });

  if (
    response.status === 400 ||
    response.status === 401 ||
    response.status === 403
  ) {
    throw await createApiError(response);
  }

  if (!response.ok || !response.body) {
    return planTrip({ ...tripParams, accessToken: token });
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let completedData = null;

  let reading = true;
  while (reading) {
    const { value, done } = await reader.read();
    if (done) {
      reading = false;
      break;
    }
    buffer += decoder.decode(value, { stream: true });

    const frames = buffer.split("\n\n");
    buffer = frames.pop() || "";

    for (const frame of frames) {
      const dataLines = frame
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trim());
      if (!dataLines.length) continue;

      let eventPayload;
      try {
        eventPayload = JSON.parse(dataLines.join("\n"));
      } catch {
        continue;
      }

      if (eventPayload.event === "checkpoint" && onCheckpoint) {
        onCheckpoint(eventPayload);
      } else if (eventPayload.event === "error") {
        throw new Error(eventPayload.error || "Trip planning failed.");
      } else if (eventPayload.event === "complete" && eventPayload.data) {
        completedData = eventPayload.data;
      }
    }
  }

  if (completedData) {
    return completedData;
  }
  return planTrip({ ...tripParams, accessToken: token });
};

export const selectTripOptions = async ({
  trip_request,
  current_itinerary,
  selected_flight_id = null,
  selected_stay_id = null,
  selected_transport_id = null,
  accessToken = null,
}) => {
  const response = await apiFetch(`/api/trips/select-options`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      trip_request,
      current_itinerary,
      selected_flight_id,
      selected_stay_id,
      selected_transport_id,
    }),
  });

  if (!response.ok) {
    throw await createApiError(response);
  }

  const payload = await response.json();
  return payload.data;
};

export const approveTripBooking = async ({
  trip_request,
  current_itinerary,
  approved,
  approval_notes = null,
  idempotency_key = null,
  thread_id = null,
  accessToken = null,
}) => {
  const response = await apiFetch(`/api/trips/approve-booking`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      trip_request,
      current_itinerary,
      approved: Boolean(approved),
      approval_notes: approval_notes || null,
      idempotency_key: idempotency_key || null,
      thread_id: thread_id || null,
    }),
  });

  if (!response.ok) {
    throw await createApiError(response);
  }

  const payload = await response.json();
  return payload.data;
};

export const submitTripFeedback = async ({
  request_id = null,
  thread_id = null,
  destination,
  rating,
  reason_tags = [],
  comment = null,
  overrode_flight = false,
  overrode_stay = false,
  overrode_transport = false,
  approved_booking = null,
  accessToken = null,
}) => {
  const response = await apiFetch(`/api/trips/feedback`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      request_id,
      thread_id,
      destination,
      rating,
      reason_tags,
      comment,
      overrode_flight: Boolean(overrode_flight),
      overrode_stay: Boolean(overrode_stay),
      overrode_transport: Boolean(overrode_transport),
      approved_booking,
    }),
  });

  if (!response.ok) {
    throw await createApiError(response);
  }

  const payload = await response.json();
  return payload.data;
};

export const fetchAmbientWeather = async ({
  lat = null,
  lon = null,
  city = null,
} = {}) => {
  const params = new URLSearchParams();
  if (lat !== null && lat !== undefined && lon !== null && lon !== undefined) {
    params.set("lat", `${lat}`);
    params.set("lon", `${lon}`);
  }
  if (city) {
    params.set("city", city);
  }
  const qs = params.toString();
  try {
    const response = await apiFetch(
      `/api/trips/ambient-weather${qs ? `?${qs}` : ""}`,
      {},
      { timeoutMs: 10000 }
    );
    if (!response.ok) {
      return null;
    }
    const payload = await response.json();
    return payload.data || null;
  } catch {
    return null;
  }
};

export const exploreDestination = async ({
  query,
  user_currency = null,
  chatContext = null,
  dates = null,
  accessToken = null,
}) => {
  const body = {
    query,
    user_currency: user_currency || detectBrowserCurrency(),
  };
  if (Array.isArray(chatContext) && chatContext.length > 0) {
    body.chat_context = chatContext;
  }
  if (dates) {
    body.dates = dates;
  }

  const response = await apiFetch(`/api/trips/explore`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify(body),
  });

  if (!response.ok) {
    throw await createApiError(response);
  }

  const payload = await response.json();
  return payload.data;
};

export const fetchTripWeather = async ({
  destination,
  number_of_days,
  trip_start,
}) => {
  if (!trip_start) {
    return null;
  }

  const query = new URLSearchParams({
    destination,
    number_of_days: `${number_of_days}`,
    trip_start,
  });
  const response = await apiFetch(
    `/api/trips/weather?${query.toString()}`,
    {},
    { timeoutMs: 15000 }
  );

  if (!response.ok) {
    throw new Error(await normalizeApiError(response));
  }

  const payload = await response.json();
  return payload.data;
};

export const editTrip = async ({
  trip_request,
  current_itinerary,
  message,
  accessToken = null,
}) => {
  const response = await apiFetch(`/api/trips/edit`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      trip_request,
      current_itinerary,
      message,
    }),
  });

  if (!response.ok) {
    throw await createApiError(response);
  }

  const payload = await response.json();
  return payload.data;
};

export const saveItinerary = async ({
  accessToken,
  trip_request,
  current_itinerary,
  client_request_id,
  messages,
  title,
  summary,
}) => {
  const response = await apiFetch(`/api/itineraries`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      trip_request,
      current_itinerary,
      client_request_id,
      messages,
      title: title || null,
      summary: summary || null,
    }),
  });

  if (!response.ok) {
    throw new Error(await normalizeApiError(response));
  }

  const payload = await response.json();
  return payload.data;
};

export const listSavedItineraries = async (accessToken) => {
  const response = await apiFetch(`/api/itineraries`, {
    headers: {
      ...getAuthHeaders(accessToken),
    },
  });

  if (!response.ok) {
    throw new Error(await normalizeApiError(response));
  }

  const payload = await response.json();
  return payload.data;
};

export const getSavedItinerary = async (accessToken, itineraryId) => {
  const response = await apiFetch(`/api/itineraries/${itineraryId}`, {
    headers: {
      ...getAuthHeaders(accessToken),
    },
  });

  if (!response.ok) {
    throw new Error(await normalizeApiError(response));
  }

  const payload = await response.json();
  return payload.data;
};

export const editSavedItinerary = async ({
  accessToken,
  itineraryId,
  message,
}) => {
  const response = await apiFetch(
    `/api/itineraries/${itineraryId}/edit`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(accessToken),
      },
      body: JSON.stringify({
        message,
      }),
    }
  );

  if (!response.ok) {
    throw new Error(await normalizeApiError(response));
  }

  const payload = await response.json();
  return payload.data;
};

export const deleteSavedItinerary = async ({
  accessToken,
  itineraryId,
}) => {
  const response = await apiFetch(`/api/itineraries/${itineraryId}`, {
    method: "DELETE",
    headers: {
      ...getAuthHeaders(accessToken),
    },
  });

  if (!response.ok) {
    throw new Error(await normalizeApiError(response));
  }

  const payload = await response.json();
  return payload.data;
};

export const restoreSavedItineraryVersion = async ({
  accessToken,
  itineraryId,
  versionNumber,
}) => {
  const response = await apiFetch(
    `/api/itineraries/${itineraryId}/versions/${versionNumber}/restore`,
    {
      method: "POST",
      headers: {
        ...getAuthHeaders(accessToken),
      },
    }
  );

  if (!response.ok) {
    throw new Error(await normalizeApiError(response));
  }

  const payload = await response.json();
  return payload.data;
};

export const getSavedItineraryVersion = async ({
  accessToken,
  itineraryId,
  versionNumber,
}) => {
  const response = await apiFetch(
    `/api/itineraries/${itineraryId}/versions/${versionNumber}`,
    {
      headers: {
        ...getAuthHeaders(accessToken),
      },
    }
  );

  if (!response.ok) {
    throw new Error(await normalizeApiError(response));
  }

  const payload = await response.json();
  return payload.data;
};

export const listPlannerJournals = async (accessToken) => {
  const response = await apiFetch(`/api/planner/journals`, {
    headers: {
      ...getAuthHeaders(accessToken),
    },
  });
  if (!response.ok) {
    throw await createApiError(response);
  }
  const payload = await response.json();
  return payload.data || [];
};

export const getPlannerJournal = async (accessToken, journalId) => {
  const response = await apiFetch(
    `/api/planner/journals/${journalId}`,
    {
      headers: {
        ...getAuthHeaders(accessToken),
      },
    }
  );
  if (!response.ok) {
    throw await createApiError(response);
  }
  const payload = await response.json();
  return payload.data;
};

export const upsertPlannerJournal = async ({
  accessToken,
  journal_id = null,
  title,
  active_destination = null,
  spreads = [],
  messages = [],
  trip_request = null,
  trip_data = null,
  board_items = null,
  dates = null,
}) => {
  const body = {
    journal_id,
    title,
    active_destination,
    spreads,
    messages,
    trip_request,
    trip_data,
  };
  if (Array.isArray(board_items)) {
    body.board_items = board_items;
  }
  if (dates !== null && dates !== undefined) {
    body.dates = dates;
  }

  const response = await apiFetch(`/api/planner/journals`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    throw await createApiError(response);
  }
  const payload = await response.json();
  return payload.data;
};

export const listSavedPlaces = async (accessToken) => {
  const response = await apiFetch(`/api/planner/saved-places`, {
    headers: {
      ...getAuthHeaders(accessToken),
    },
  });
  if (!response.ok) {
    throw await createApiError(response);
  }
  const payload = await response.json();
  return payload.data || [];
};

export const upsertSavedPlace = async ({
  accessToken,
  place_key,
  kind = "place",
  destination = null,
  place,
}) => {
  const response = await apiFetch(`/api/planner/saved-places`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      place_key,
      kind,
      destination,
      place,
    }),
  });
  if (!response.ok) {
    throw await createApiError(response);
  }
  const payload = await response.json();
  return payload.data;
};

export const deleteSavedPlace = async ({ accessToken, place_key }) => {
  const response = await apiFetch(
    `/api/planner/saved-places/${encodeURIComponent(place_key)}`,
    {
      method: "DELETE",
      headers: {
        ...getAuthHeaders(accessToken),
      },
    }
  );
  if (!response.ok) {
    throw await createApiError(response);
  }
  const payload = await response.json();
  return payload.data;
};

export const fetchPlannerPhoto = async ({ query, kind = "named" }) => {
  if (!query) return null;
  const params = new URLSearchParams({
    q: query,
    kind: kind || "named",
  });
  try {
    const response = await apiFetch(
      `/api/planner/photo?${params.toString()}`,
      {},
      { timeoutMs: 12000 }
    );
    if (!response.ok) {
      return null;
    }
    const payload = await response.json();
    return payload.data || null;
  } catch {
    return null;
  }
};

export const geocodePlaces = async ({ names = [], near = null }) => {
  if (!Array.isArray(names) || names.length === 0) {
    return { points: [] };
  }
  const response = await apiFetch(
    `/api/planner/geocode`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        names,
        near: near || null,
      }),
    },
    { timeoutMs: 20000 }
  );
  if (!response.ok) {
    throw await createApiError(response);
  }
  const payload = await response.json();
  return payload.data || { points: [] };
};

export const runItineraryBoardAgent = async ({
  prompt,
  dates = null,
  days = null,
  context = null,
  seed = null,
  items = [],
  accessToken = null,
}) => {
  const response = await apiFetch(`/api/planner/itinerary/agent`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      prompt,
      dates: dates || null,
      days: days || null,
      context: context || null,
      seed: seed || null,
      items: Array.isArray(items) ? items : [],
    }),
  });
  if (!response.ok) {
    throw await createApiError(response);
  }
  const payload = await response.json();
  return payload.data;
};

export const askPlannerBoard = async ({
  prompt,
  place = null,
  dates = null,
  saved = [],
  context = null,
  accessToken = null,
}) => {
  const response = await apiFetch(`/api/planner/ask`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      prompt,
      place: place || null,
      dates: dates || null,
      saved: Array.isArray(saved) ? saved : [],
      context: context || null,
    }),
  });
  if (!response.ok) {
    throw await createApiError(response);
  }
  const payload = await response.json();
  return payload.data;
};
