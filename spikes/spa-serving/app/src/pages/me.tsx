import { useEffect, useState } from "preact/hooks";
import { getJSON } from "../api";
import type { Me as MeBody } from "../contract/whoami";
import { useTitle } from "../title";

export const title = "Me";

type State =
  | { kind: "loading" }
  | { kind: "signed-out" }
  | { kind: "refused" }
  | { kind: "error"; status: number }
  | { kind: "ok"; me: MeBody };

export function Me() {
  useTitle(title);
  const [state, setState] = useState<State>({ kind: "loading" });
  useEffect(() => {
    getJSON<MeBody>("/api/whoami/me").then((r) => {
      if (r.kind === "ok") setState({ kind: "ok", me: r.body });
      else if (r.kind === "signed-out") setState({ kind: "signed-out" });
      else if (r.status === 403) setState({ kind: "refused" });
      else setState({ kind: "error", status: r.status });
    });
  }, []);
  switch (state.kind) {
    case "loading":
      return <p id="me-loading">Loading…</p>;
    case "signed-out":
      return (
        <p id="me-signed-out">
          Not signed in. <a href="/login?return_to=%2Fme">Sign in</a>
        </p>
      );
    case "refused":
      return <p id="me-refused">Signed in, but not in whoami's group.</p>;
    case "error":
      return <p id="me-error">whoami answered {state.status}.</p>;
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
