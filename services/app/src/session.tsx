import { createContext, type ComponentChildren } from "preact";
import { useContext, useEffect, useState } from "preact/hooks";
import { useLocation } from "preact-iso";
import { getJSON } from "./api";

// The gateway's GET /api/session (ADR 0018): the signed-in user's
// namuroh_uid and groups, from the gateway's own access token. A hint for
// what to show, not a guard: each service checks the group itself (ADR 0007).
export interface SessionBody {
  namuroh_uid: string;
  groups: string[];
}

// The group the admin area is shown to.
export const ADMIN_GROUP = "admin";

export type Session =
  | { kind: "loading" }
  | { kind: "signed-out" }
  | { kind: "failed"; status: number }
  | { kind: "signed-in"; uid: string; groups: string[] };

interface SessionState {
  session: Session;
  // The page the visitor was on when signed out, for the notice's sign-in.
  notice: string | null;
  signedOut: (from: string) => void;
  dismiss: () => void;
}

const SessionContext = createContext<SessionState>({
  session: { kind: "loading" },
  notice: null,
  signedOut: () => {},
  dismiss: () => {},
});

// Asked once per page load, in the browser only: a pre-rendered file shows
// "loading", and hydration matches it.
export function SessionProvider({ children }: { children: ComponentChildren }) {
  const { path, route } = useLocation();
  const [session, setSession] = useState<Session>({ kind: "loading" });
  const [notice, setNotice] = useState<string | null>(null);
  useEffect(() => {
    getJSON<SessionBody>("/api/session").then((r) => {
      if (r.kind === "ok") setSession({ kind: "signed-in", uid: r.body.namuroh_uid, groups: r.body.groups });
      else if (r.kind === "signed-out") setSession({ kind: "signed-out" });
      else setSession({ kind: "failed", status: r.status });
    });
  }, []);
  // The notice belongs to the home page it was shown on.
  useEffect(() => {
    if (path !== "/") setNotice(null);
  }, [path]);
  // A 401 for a page that needs sign-in (decided 2026-12-17, ADR 0018): the
  // home page, in place, with a notice and a sign-in back to that page. The
  // history entry is replaced, so Back doesn't return to a page that would
  // send the visitor home again.
  const signedOut = (from: string) => {
    setSession({ kind: "signed-out" });
    setNotice(from);
    route("/", true);
  };
  const value = { session, notice, signedOut, dismiss: () => setNotice(null) };
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  return useContext(SessionContext).session;
}

// For a page that needs sign-in: call it with the page's address on a 401.
export function useSignedOut(): (from: string) => void {
  return useContext(SessionContext).signedOut;
}

export function useSignedOutNotice(): { notice: string | null; dismiss: () => void } {
  const { notice, dismiss } = useContext(SessionContext);
  return { notice, dismiss };
}

export function isAdmin(s: Session): boolean {
  return s.kind === "signed-in" && s.groups.includes(ADMIN_GROUP);
}
