// Calls to the services through the gateway, on the same origin (ADR 0018):
// the browser sends the session cookie itself, and Origin on writes. The app
// holds no token. A body is cast to its contract's type, not checked
// (ADR 0008, rule 3).
export type Result<T> =
  | { kind: "ok"; body: T; date: string | null }
  | { kind: "signed-out" }
  | { kind: "failed"; status: number };

// Signed out, the gateway answers 401 under /api/, never a redirect.
// `status` 0: the request got no answer at all. `date`: the answer's Date,
// the server's clock (quake watch's staleness, ADR 0024). `options`: to abort
// the request, or keep it out of the browser's cache.
export async function getJSON<T>(path: string, options: Pick<RequestInit, "signal" | "cache"> = {}): Promise<Result<T>> {
  let r: Response;
  try {
    r = await fetch(path, { ...options, headers: { Accept: "application/json" } });
  } catch {
    return { kind: "failed", status: 0 };
  }
  if (r.status === 401) return { kind: "signed-out" };
  if (!r.ok) return { kind: "failed", status: r.status };
  return { kind: "ok", body: (await r.json()) as T, date: r.headers.get("Date") };
}

// A call that may change something, or whose answer's version matters: the
// status, the body if any (as JSON), the error's message from the service's
// error shape, and the ETag, the version a later write names in If-Match.
export type Answer<T> =
  | { kind: "ok"; status: number; body: T | null; etag: string | null }
  | { kind: "signed-out" }
  | { kind: "failed"; status: number; error: string | null };

export async function call<T>(
  method: string,
  path: string,
  options: { body?: unknown; headers?: Record<string, string> } = {},
): Promise<Answer<T>> {
  const headers: Record<string, string> = { Accept: "application/json", ...options.headers };
  let body: string | undefined;
  if (options.body !== undefined) {
    body = JSON.stringify(options.body);
    headers["Content-Type"] = "application/json";
  }
  let r: Response;
  try {
    r = await fetch(path, { method, headers, body, cache: "no-store" });
  } catch {
    return { kind: "failed", status: 0, error: null };
  }
  if (r.status === 401) return { kind: "signed-out" };
  const text = await r.text();
  let json: unknown = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = null;
  }
  if (!r.ok) {
    const error = json && typeof (json as { error?: unknown }).error === "string" ? (json as { error: string }).error : null;
    return { kind: "failed", status: r.status, error };
  }
  return { kind: "ok", status: r.status, body: json as T | null, etag: r.headers.get("ETag") };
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
