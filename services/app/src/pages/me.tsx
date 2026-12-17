import { useEffect, useState } from "preact/hooks";
import { useLocation } from "preact-iso";
import { getJSON } from "../api";
import type { Me as MeBody } from "../contract/whoami";
import { useSignedOut } from "../session";
import { useTitle } from "../title";

// The signed-in user, from whoami through the gateway (ADR 0018). Signed
// out, whoami's 401 sends the visitor home with a notice.
export const title = "Me";

type State =
  | { kind: "loading" }
  | { kind: "refused" }
  | { kind: "failed"; status: number }
  | { kind: "ok"; me: MeBody };

export function Me() {
  useTitle(title);
  const { url } = useLocation();
  const signedOut = useSignedOut();
  const [state, setState] = useState<State>({ kind: "loading" });
  useEffect(() => {
    // An answer that comes after the visitor has moved on is dropped.
    let here = true;
    getJSON<MeBody>("/api/whoami/me").then((r) => {
      if (!here) return;
      if (r.kind === "ok") setState({ kind: "ok", me: r.body });
      else if (r.kind === "signed-out") signedOut(url);
      else if (r.status === 403) setState({ kind: "refused" });
      else setState({ kind: "failed", status: r.status });
    });
    return () => {
      here = false;
    };
  }, []);
  switch (state.kind) {
    case "loading":
      return <p id="me-loading">Loading…</p>;
    case "refused":
      return <p id="me-refused">Signed in, but not in whoami's group.</p>;
    case "failed":
      return <p id="me-error">{state.status ? `whoami answered ${state.status}.` : "whoami didn't answer."}</p>;
    case "ok":
      return (
        <dl id="me">
          <dt>namuroh_uid</dt>
          <dd id="uid">{state.me.namuroh_uid}</dd>
          <dt>groups</dt>
          <dd id="groups">{state.me.groups.join(", ")}</dd>
        </dl>
      );
  }
}
