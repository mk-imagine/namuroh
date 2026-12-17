// Calls to the services through the gateway, on the same origin (ADR 0018):
// the browser sends the session cookie itself, and Origin on writes. The app
// holds no token. A body is cast to its contract's type, not checked
// (ADR 0008, rule 3).
export type Result<T> =
  | { kind: "ok"; body: T }
  | { kind: "signed-out" }
  | { kind: "failed"; status: number };

// Signed out, the gateway answers 401 under /api/, never a redirect.
// `status` 0: the request got no answer at all.
export async function getJSON<T>(path: string): Promise<Result<T>> {
  let r: Response;
  try {
    r = await fetch(path, { headers: { Accept: "application/json" } });
  } catch {
    return { kind: "failed", status: 0 };
  }
  if (r.status === 401) return { kind: "signed-out" };
  if (!r.ok) return { kind: "failed", status: r.status };
  return { kind: "ok", body: (await r.json()) as T };
}

// The gateway's sign-in, a full page load, back to `path` afterward.
export function signInHref(path: string): string {
  return `/login?return_to=${encodeURIComponent(path)}`;
}

// The gateway's sign-out is a POST (ADR 0006, item 6), then a fresh load.
export async function signOut(): Promise<void> {
  await fetch("/logout", { method: "POST" });
  location.assign("/");
}
