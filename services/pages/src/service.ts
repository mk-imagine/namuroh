// The pages service's routes (contracts/pages):
//   GET /published/{slug}  a published page, to anyone: no token. The
//                          gateway forwards it with none, signed in or not
//                          (PUBLIC_READS). HEAD too.
//   GET /all               every page, drafts included, for the admin group.
// Each path is named for what it returns.
// Every other path, unknown ones included, is behind the token check, as in
// whoami, so a caller without a valid token learns nothing about which paths
// exist.
import type { IncomingMessage, ServerResponse } from "node:http";
import type { PageList, Slug } from "../contract/contract.ts";
import { type Store, Unavailable } from "./db.ts";
import { shape, writeError, writeJSON } from "./platform/http.ts";
import { log } from "./platform/log.ts";
import type { Checked } from "./platform/token.ts";

export interface Checker {
  check(req: IncomingMessage): Promise<Checked>;
}

const PUBLISHED = /^\/published\/([^/]+)$/;

export function handler(store: Store, checker: Checker) {
  // The contract's Slug: its pattern, length and reserved list (ADR 0019).
  const isSlug = shape<Slug>("Slug");

  async function page(res: ServerResponse, raw: string): Promise<void> {
    let slug: string;
    try {
      slug = decodeURIComponent(raw);
    } catch {
      return writeError(res, 400, "not a page's address");
    }
    if (!isSlug(slug)) return writeError(res, 400, "not a page's address");
    const p = await store.published(slug);
    if (!p) return writeError(res, 404, "no such page");
    writeJSON(res, 200, p, { "Cache-Control": "no-cache" });
  }

  async function route(req: IncomingMessage, res: ServerResponse, path: string): Promise<void> {
    const method = req.method ?? "";
    const m = PUBLISHED.exec(path);
    // A published page is public: no token is read, so its answer is the
    // same for everyone.
    if (m && (method === "GET" || method === "HEAD")) return page(res, m[1]!);

    const checked = await checker.check(req);
    if (!("user" in checked)) {
      log.info("refused a request", { method, path, status: checked.status, reason: checked.reason });
      return writeError(res, checked.status, checked.public, checked.status === 401 ? { "WWW-Authenticate": "Bearer" } : {});
    }
    if (path === "/all") {
      if (method !== "GET") return writeError(res, 405, "method not allowed", { Allow: "GET" });
      const body: PageList = { pages: await store.list() };
      return writeJSON(res, 200, body, { "Cache-Control": "no-store" });
    }
    if (m) return writeError(res, 405, "method not allowed", { Allow: "GET, HEAD" });
    writeError(res, 404, "not found");
  }

  return async (req: IncomingMessage, res: ServerResponse): Promise<void> => {
    const path = new URL(req.url ?? "/", "http://service").pathname;
    try {
      await route(req, res, path);
    } catch (e) {
      if (e instanceof Unavailable) return writeError(res, 503, "the database is unavailable");
      log.error("request failed", { method: req.method, path, error: String(e).split("\n")[0] });
      if (!res.headersSent) writeError(res, 500, "internal error");
    }
  };
}
