import { useEffect, useState } from "preact/hooks";
import { getJSON, signInHref } from "../api";
import type { Me as MeBody } from "../contract/whoami";
import { useTitle } from "../title";

// The signed-in user, from whoami through the gateway (ADR 0018).
export const title = "Me";

type State =
  | { kind: "loading" }
  | { kind: "signed-out" }
  | { kind: "refused" }
  | { kind: "failed"; status: number }
  | { kind: "ok"; me: MeBody };

export function Me() {
  useTitle(title);
  const [state, setState] = useState<State>({ kind: "loading" });
  useEffect(() => {
    getJSON<MeBody>("/api/whoami/me").then((r) => {
      if (r.kind === "ok") setState({ kind: "ok", me: r.body });
      else if (r.kind === "signed-out") setState({ kind: "signed-out" });
      else if (r.status === 403) setState({ kind: "refused" });
      else setState({ kind: "failed", status: r.status });
    });
  }, []);
  switch (state.kind) {
    case "loading":
      return <p id="me-loading">Loading…</p>;
    case "signed-out":
      return (
        <p id="me-signed-out">
          Not signed in. <a href={signInHref("/me")}>Sign in</a>
        </p>
      );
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
