import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

import {
  getSupabaseClient,
  isSessionExpiringSoon,
  isSupabaseConfigured,
  refreshSupabaseSession,
} from "../utils/supabaseClient.js";

const AuthContext = createContext(null);

export const AuthProvider = ({ children }) => {
  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(isSupabaseConfigured);

  useEffect(() => {
    if (!isSupabaseConfigured) {
      setLoading(false);
      return undefined;
    }

    let isActive = true;
    let unsubscribe = null;

    const bootstrapSession = async () => {
      const supabase = await getSupabaseClient();
      if (!supabase || !isActive) {
        return;
      }

      const {
        data: { session: currentSession },
      } = await supabase.auth.getSession();

      let activeSession = currentSession;
      if (currentSession && isSessionExpiringSoon(currentSession)) {
        const refreshed = await refreshSupabaseSession();
        if (refreshed) {
          activeSession = refreshed;
        }
      }

      if (isActive) {
        setSession(activeSession);
        setLoading(false);
      }

      const {
        data: { subscription },
      } = supabase.auth.onAuthStateChange((_, nextSession) => {
        if (isActive) {
          setSession((prev) => {
            if (
              prev?.access_token === nextSession?.access_token &&
              prev?.user?.id === nextSession?.user?.id
            ) {
              return prev;
            }
            return nextSession;
          });
          setLoading(false);
        }
      });
      unsubscribe = () => subscription.unsubscribe();
    };

    bootstrapSession();

    const handleVisibilityChange = async () => {
      if (document.visibilityState !== "visible" || !isActive) {
        return;
      }
      const supabase = await getSupabaseClient();
      if (!supabase || !isActive) {
        return;
      }
      const {
        data: { session: currentSession },
      } = await supabase.auth.getSession();
      if (currentSession && isSessionExpiringSoon(currentSession)) {
        const refreshed = await refreshSupabaseSession();
        if (isActive && refreshed) {
          setSession(refreshed);
        }
      }
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);

    return () => {
      isActive = false;
      unsubscribe?.();
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, []);

  const refreshSession = useCallback(async () => {
    const refreshed = await refreshSupabaseSession();
    if (refreshed) {
      setSession(refreshed);
    }
    return refreshed;
  }, []);

  const signInWithOtp = useCallback(async (email, redirectTo = null) => {
    const supabase = await getSupabaseClient();
    if (!supabase) {
      throw new Error("Supabase auth is not configured.");
    }

    const targetUrl =
      redirectTo || `${window.location.origin}${window.location.pathname}`;
    const { error } = await supabase.auth.signInWithOtp({
      email,
      options: {
        emailRedirectTo: targetUrl,
      },
    });
    if (error) {
      throw error;
    }
  }, []);

  const signInWithGoogle = useCallback(async (redirectTo = null) => {
    const supabase = await getSupabaseClient();
    if (!supabase) {
      throw new Error("Supabase auth is not configured.");
    }

    const targetUrl =
      redirectTo || `${window.location.origin}${window.location.pathname}`;
    const { error } = await supabase.auth.signInWithOAuth({
      provider: "google",
      options: {
        redirectTo: targetUrl,
      },
    });
    if (error) {
      throw error;
    }
  }, []);

  const signOut = useCallback(async () => {
    const supabase = await getSupabaseClient();
    if (!supabase) {
      return;
    }
    const { error } = await supabase.auth.signOut();
    if (error) {
      throw error;
    }
  }, []);

  const value = useMemo(
    () => ({
      isConfigured: isSupabaseConfigured,
      loading,
      session,
      user: session?.user || null,
      accessToken: session?.access_token || null,
      refreshSession,
      signInWithOtp,
      signInWithGoogle,
      signOut,
    }),
    [loading, refreshSession, session, signInWithGoogle, signInWithOtp, signOut]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used inside AuthProvider.");
  }
  return context;
};
