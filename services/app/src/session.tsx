import { createContext, type ComponentChildren } from "preact";
import { useContext, useEffect, useState } from "preact/hooks";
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

const SessionContext = createContext<Session>({ kind: "loading" });

// Asked once per page load, in the browser only: a pre-rendered file shows
// "loading", and hydration matches it.
export function SessionProvider({ children }: { children: ComponentChildren }) {
  const [session, setSession] = useState<Session>({ kind: "loading" });
  useEffect(() => {
    getJSON<SessionBody>("/api/session").then((r) => {
      if (r.kind === "ok") setSession({ kind: "signed-in", uid: r.body.namuroh_uid, groups: r.body.groups });
      else if (r.kind === "signed-out") setSession({ kind: "signed-out" });
      else setSession({ kind: "failed", status: r.status });
    });
  }, []);
  return <SessionContext.Provider value={session}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  return useContext(SessionContext);
}

export function isAdmin(s: Session): boolean {
  return s.kind === "signed-in" && s.groups.includes(ADMIN_GROUP);
}
