// Liveness for Compose's healthcheck, apart from the API (ADR 0008): a
// second listener on the container's loopback alone, so no other container,
// and no request through the gateway, can reach it. It answers 200 while the
// API's server is listening, and logs nothing, so a probe every 2 s adds no
// line to the service's log. Asking a contract route without a token instead
// (GET /all, 401) logged each probe as a refused request, about 37,000 lines
// a day, pushing real logs out of Docker's rotation (2026-12-18).
//   node src/main.ts healthcheck   exit 0 if it answers 200
import { createServer, type Server } from "node:http";

export const LIVENESS_HOST = "127.0.0.1";
export const LIVENESS_PORT = 8081;

export function livenessServer(up: () => boolean): Server {
  return createServer((_req, res) => {
    const ok = up();
    res.writeHead(ok ? 200 : 503, { "Content-Type": "text/plain", "Cache-Control": "no-store" }).end(ok ? "ok\n" : "not listening\n");
  });
}

export async function healthy(url = `http://${LIVENESS_HOST}:${LIVENESS_PORT}/`): Promise<boolean> {
  const r = await fetch(url, { signal: AbortSignal.timeout(3_000) }).catch(() => null);
  await r?.body?.cancel();
  return r?.status === 200;
}
