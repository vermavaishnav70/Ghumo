const supabaseUrl = import.meta.env.VITE_SUPABASE_URL;
const supabaseAnonKey = import.meta.env.VITE_SUPABASE_ANON_KEY;

export const isSupabaseConfigured = Boolean(supabaseUrl && supabaseAnonKey);

let supabaseClientPromise = null;
let inFlightRefreshPromise = null;

const TOKEN_REFRESH_BUFFER_SECONDS = 60;

export const getSupabaseClient = async () => {
  if (!isSupabaseConfigured) {
    return null;
  }

  if (!supabaseClientPromise) {
    supabaseClientPromise = import("@supabase/supabase-js").then(
      ({ createClient }) =>
        createClient(supabaseUrl, supabaseAnonKey, {
          auth: {
            autoRefreshToken: true,
            persistSession: true,
            detectSessionInUrl: true,
          },
        })
    );
  }

  return supabaseClientPromise;
};

export const isSessionExpiringSoon = (
  session,
  bufferSeconds = TOKEN_REFRESH_BUFFER_SECONDS
) => {
  if (!session?.expires_at) {
    return false;
  }
  const nowSeconds = Math.floor(Date.now() / 1000);
  return Number(session.expires_at) <= nowSeconds + bufferSeconds;
};

/**
 * Deduplicated session refresh so concurrent 401s or tab-focus wakeups never
 * race on Supabase refresh token rotation.
 */
export const refreshSupabaseSession = async () => {
  if (!isSupabaseConfigured) {
    return null;
  }
  if (inFlightRefreshPromise) {
    return inFlightRefreshPromise;
  }

  inFlightRefreshPromise = (async () => {
    try {
      const supabase = await getSupabaseClient();
      if (!supabase) {
        return null;
      }
      const { data, error } = await supabase.auth.refreshSession();
      if (error || !data?.session?.access_token) {
        return null;
      }
      return data.session;
    } catch {
      return null;
    } finally {
      inFlightRefreshPromise = null;
    }
  })();

  return inFlightRefreshPromise;
};

/**
 * Returns a fresh Supabase access token, transparently refreshing if the
 * cached session is expired or within 60 seconds of expiring.
 */
export const getFreshAccessToken = async (fallbackToken = null) => {
  if (!isSupabaseConfigured) {
    return fallbackToken;
  }
  try {
    const supabase = await getSupabaseClient();
    if (!supabase) {
      return fallbackToken;
    }
    const {
      data: { session },
    } = await supabase.auth.getSession();

    if (!session) {
      return fallbackToken;
    }

    if (isSessionExpiringSoon(session)) {
      const refreshed = await refreshSupabaseSession();
      return refreshed?.access_token || session.access_token || fallbackToken;
    }

    return session.access_token || fallbackToken;
  } catch {
    return fallbackToken;
  }
};
