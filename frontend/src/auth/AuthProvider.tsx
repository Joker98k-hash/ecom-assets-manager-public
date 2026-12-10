import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { errorMessage, onUnauthorized, setCsrfToken, apiRequest } from "../api/client";
import type { SessionExchange, SessionMe } from "../api/types";

export type AuthStatus = "checking" | "authenticated" | "unauthenticated";

interface AuthContextValue {
  status: AuthStatus;
  actor: string | null;
  via: string | null;
  /** nonce 交换失败等启动期错误，展示在授权提示里。 */
  bootstrapError: string | null;
  recheck: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue>({
  status: "checking",
  actor: null,
  via: null,
  bootstrapError: null,
  recheck: async () => undefined,
});

function readNonceFromHash(): string | null {
  if (typeof window === "undefined") return null;
  const raw = window.location.hash.startsWith("#") ? window.location.hash.slice(1) : window.location.hash;
  if (!raw) return null;
  return new URLSearchParams(raw).get("nonce");
}

function clearHash(): void {
  window.history.replaceState(null, "", window.location.pathname + window.location.search);
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("checking");
  const [actor, setActor] = useState<string | null>(null);
  const [via, setVia] = useState<string | null>(null);
  const [bootstrapError, setBootstrapError] = useState<string | null>(null);
  // StrictMode 会重复执行 effect：用 ref 保证 nonce 交换与首次会话检查只执行一次。
  const bootstrapRef = useRef<Promise<void> | null>(null);

  const checkSession = useCallback(async () => {
    try {
      const me = await apiRequest<SessionMe>("/api/v1/session/me");
      setActor(me.actor);
      setVia(me.via);
      setStatus("authenticated");
    } catch {
      setActor(null);
      setVia(null);
      setStatus("unauthenticated");
    }
  }, []);

  const recheck = useCallback(async () => {
    setStatus("checking");
    await checkSession();
  }, [checkSession]);

  useEffect(() => {
    const unsubscribe = onUnauthorized(() => {
      setActor(null);
      setVia(null);
      setStatus("unauthenticated");
    });

    if (!bootstrapRef.current) {
      bootstrapRef.current = (async () => {
        const nonce = readNonceFromHash();
        if (nonce) {
          // 先清除 fragment，避免刷新时重复消费一次性 nonce。
          clearHash();
          try {
            const exchanged = await apiRequest<SessionExchange>("/api/v1/session/exchange", {
              method: "POST",
              json: { nonce },
            });
            setCsrfToken(exchanged.csrf_token);
          } catch (error) {
            setBootstrapError(errorMessage(error));
          }
        }
        await checkSession();
      })();
    }

    return unsubscribe;
  }, [checkSession]);

  const value = useMemo<AuthContextValue>(
    () => ({ status, actor, via, bootstrapError, recheck }),
    [status, actor, via, bootstrapError, recheck],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  return useContext(AuthContext);
}
