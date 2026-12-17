// Calls to the services, through the gateway, on the same origin: the
// browser sends the session cookie itself, and Origin on writes (ADR 0006).
// The body is cast to the contract's type, not checked (ADR 0008, rule 3).
export type Result<T> =
  | { kind: "ok"; body: T }
  | { kind: "signed-out" }
  | { kind: "failed"; status: number };

export async function getJSON<T>(path: string): Promise<Result<T>> {
  // The gateway answers a signed-out GET with a redirect to sign-in. Followed,
  // it ends at Keycloak's origin and fetch fails without saying why; held
  // back, it is an opaque redirect the app can tell apart.
  const r = await fetch(path, { headers: { Accept: "application/json" }, redirect: "manual" });
  if (r.type === "opaqueredirect" || r.status === 401) return { kind: "signed-out" };
  if (!r.ok) return { kind: "failed", status: r.status };
  return { kind: "ok", body: (await r.json()) as T };
}
