import { detectBrowserCurrency } from "./currency.js";

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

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
  accessToken = null,
}) => {
  const response = await fetch(`${API_BASE_URL}/api/trips/intake`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      prompt,
      current_spec,
      answers,
      user_currency: user_currency || detectBrowserCurrency(),
    }),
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
  const response = await fetch(`${API_BASE_URL}/api/trips/plan`, {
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

  const response = await fetch(`${API_BASE_URL}/api/trips/plan/stream`, {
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

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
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
  const response = await fetch(`${API_BASE_URL}/api/trips/select-options`, {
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
  const response = await fetch(`${API_BASE_URL}/api/trips/approve-booking`, {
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
  const response = await fetch(`${API_BASE_URL}/api/trips/feedback`, {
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
    const response = await fetch(
      `${API_BASE_URL}/api/trips/ambient-weather${qs ? `?${qs}` : ""}`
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
  accessToken = null,
}) => {
  const response = await fetch(`${API_BASE_URL}/api/trips/explore`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      query,
      user_currency: user_currency || detectBrowserCurrency(),
    }),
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
  const response = await fetch(`${API_BASE_URL}/api/trips/weather?${query.toString()}`);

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
  const response = await fetch(`${API_BASE_URL}/api/trips/edit`, {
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
  const response = await fetch(`${API_BASE_URL}/api/itineraries`, {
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
  const response = await fetch(`${API_BASE_URL}/api/itineraries`, {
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
  const response = await fetch(`${API_BASE_URL}/api/itineraries/${itineraryId}`, {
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
  const response = await fetch(
    `${API_BASE_URL}/api/itineraries/${itineraryId}/edit`,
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
  const response = await fetch(`${API_BASE_URL}/api/itineraries/${itineraryId}`, {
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
  const response = await fetch(
    `${API_BASE_URL}/api/itineraries/${itineraryId}/versions/${versionNumber}/restore`,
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
  const response = await fetch(
    `${API_BASE_URL}/api/itineraries/${itineraryId}/versions/${versionNumber}`,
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
  const response = await fetch(`${API_BASE_URL}/api/planner/journals`, {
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
  const response = await fetch(
    `${API_BASE_URL}/api/planner/journals/${journalId}`,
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
}) => {
  const response = await fetch(`${API_BASE_URL}/api/planner/journals`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(accessToken),
    },
    body: JSON.stringify({
      journal_id,
      title,
      active_destination,
      spreads,
      messages,
      trip_request,
      trip_data,
    }),
  });
  if (!response.ok) {
    throw await createApiError(response);
  }
  const payload = await response.json();
  return payload.data;
};

export const listSavedPlaces = async (accessToken) => {
  const response = await fetch(`${API_BASE_URL}/api/planner/saved-places`, {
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
  const response = await fetch(`${API_BASE_URL}/api/planner/saved-places`, {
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
  const response = await fetch(
    `${API_BASE_URL}/api/planner/saved-places/${encodeURIComponent(place_key)}`,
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
