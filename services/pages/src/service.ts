// The pages service's routes (contracts/pages):
//   GET /published/{slug}  a published page, to anyone: no token. The
//                          gateway forwards it with none, signed in or not
//                          (PUBLIC_READS). HEAD too.
//   GET /published         published pages' slugs and times, 200 at a time,
//                          to anyone: the renderer's rebuild reads it, with
//                          no token (ADR 0019). HEAD too.
//   GET /all               every page, drafts included, for the admin group.
//   GET /all/{slug}        one page, draft or not, with its version (ETag),
//                          for the admin group's editor.
//   PUT /all/{slug}        creates (If-None-Match: *) or replaces (If-Match)
//                          a page: 201 or 200, with its new ETag.
//   DELETE /all/{slug}     deletes a page (If-Match): 200.
//   POST /all/{slug}/render  asks the renderer to bring the page's file up
//                          to date, for a save that wasn't rendered.
// After a save or a delete commits, the service calls the renderer
// (src/render.ts) and answers whether the page was rendered; a render
// failure never fails the save (ADR 0019).
// Each path is named for what it returns. Every write is conditional, so a
// change made elsewhere since the editor loaded the page, in another tab, is
// never overwritten or deleted unseen: 412, and without a condition 428.
// Every other path, unknown ones included, is behind the token check, as in
// whoami, so a caller without a valid token learns nothing about which paths
// exist.
import type { IncomingMessage, ServerResponse } from "node:http";
import type { PageInput, PageList, PageRecord, PublishedList, Rendered, Slug } from "../contract/contract.ts";
import { type Store, Unavailable, type Versioned } from "./db.ts";
import { readJSON, shape, writeError, writeJSON } from "./platform/http.ts";
import { log } from "./platform/log.ts";
import type { Checked } from "./platform/token.ts";
import type { Renderer } from "./render.ts";

export interface Checker {
  check(req: IncomingMessage): Promise<Checked>;
}

// A request body's most bytes: any valid page as JSON.stringify sends it,
// 200,000 characters of Markdown at up to 6 bytes each (a control character
// escaped as \u00XX) plus the title and description, is under 1.21 MB.
export const MAX_BODY = 2 << 20;

const PUBLISHED = /^\/published\/([^/]+)$/;
const ONE = /^\/all\/([^/]+)$/;
const RENDER = /^\/all\/([^/]+)\/render$/;
// One strong entity tag, as this service gives them: no list, no *, no W/.
const ENTITY_TAG = /^"([^"]+)"$/;

export function handler(store: Store, checker: Checker, renderer: Renderer) {
  // The contract's Slug: its pattern, length and reserved list (ADR 0019).
  const isSlug = shape<Slug>("Slug");
  const isPageInput = shape<PageInput>("PageInput");

  // The path's slug, decoded and checked; null after answering 400.
  function slugOf(res: ServerResponse, raw: string): string | null {
    let slug: string;
    try {
      slug = decodeURIComponent(raw);
    } catch {
      writeError(res, 400, "not a page's address");
      return null;
    }
    if (!isSlug(slug)) {
      writeError(res, 400, "not a page's address");
      return null;
    }
    return slug;
  }

  async function published(res: ServerResponse, raw: string): Promise<void> {
    const slug = slugOf(res, raw);
    if (slug === null) return;
    const p = await store.published(slug);
    if (!p) return writeError(res, 404, "no such page");
    writeJSON(res, 200, p, { "Cache-Control": "no-cache" });
  }

  // The published list, a page at a time; after, the last answer's next.
  async function publishedList(res: ServerResponse, query: URLSearchParams): Promise<void> {
    const after = query.get("after");
    if (after !== null && (query.getAll("after").length > 1 || !isSlug(after))) {
      return writeError(res, 400, "after must be one page's address, the last answer's next");
    }
    const body: PublishedList = await store.publishedList(after);
    writeJSON(res, 200, body, { "Cache-Control": "no-cache" });
  }

  // After the commit, never before: the renderer reads the page back from
  // GET /published/{slug}, so it must see what was saved.
  function rendered(slug: string): Promise<boolean> {
    return renderer.render(slug);
  }

  function answer(res: ServerResponse, status: 200 | 201, v: Versioned, wasRendered: boolean): void {
    const body: PageRecord = { ...v.page, rendered: wasRendered };
    writeJSON(res, status, body, { "Cache-Control": "no-store", ETag: `"${v.version}"` });
  }

  // If-Match's entity tag: undefined when it isn't sent, null after
  // answering 400 for one that isn't a single strong tag.
  function ifMatch(req: IncomingMessage, res: ServerResponse): string | undefined | null {
    const h = req.headers["if-match"];
    if (h === undefined) return undefined;
    const m = ENTITY_TAG.exec(h.trim());
    if (!m) {
      writeError(res, 400, "If-Match must be one entity tag, as GET or PUT gave it");
      return null;
    }
    return m[1]!;
  }

  async function one(req: IncomingMessage, res: ServerResponse, method: string, raw: string): Promise<void> {
    if (method !== "GET" && method !== "PUT" && method !== "DELETE") {
      return writeError(res, 405, "method not allowed", { Allow: "GET, PUT, DELETE" });
    }
    const slug = slugOf(res, raw);
    if (slug === null) return;

    if (method === "GET") {
      const v = await store.get(slug);
      if (!v) return writeError(res, 404, "no such page");
      // The editor's read: nothing was rendered, so no rendered field.
      return writeJSON(res, 200, v.page satisfies PageRecord, { "Cache-Control": "no-store", ETag: `"${v.version}"` });
    }

    if (method === "DELETE") {
      const tag = ifMatch(req, res);
      if (tag === null) return;
      if (tag === undefined) {
        // Nothing to delete is 404 whatever the condition (RFC 9110, 13.2.1).
        if (!(await store.get(slug))) return writeError(res, 404, "no such page");
        return writeError(res, 428, "send If-Match with the page's ETag");
      }
      const removed = await store.remove(slug, tag);
      if (removed === "missing") return writeError(res, 404, "no such page");
      if (removed === "changed") return writeError(res, 412, "the page changed since it was loaded");
      const body: Rendered = { rendered: await rendered(slug) };
      log.info("deleted a page", { slug, rendered: body.rendered });
      return writeJSON(res, 200, body, { "Cache-Control": "no-store" });
    }

    // PUT: the body first, so a bad one is 400 (or 413) whatever the headers.
    const body = await readJSON(req, isPageInput, MAX_BODY);
    if (!body.ok) return writeError(res, body.status, body.error);
    const tag = ifMatch(req, res);
    if (tag === null) return;
    const none = req.headers["if-none-match"];
    if (tag !== undefined && none !== undefined) return writeError(res, 400, "send If-Match or If-None-Match, not both");
    if (none !== undefined && none.trim() !== "*") return writeError(res, 400, "If-None-Match must be *");
    if (tag === undefined && none === undefined) {
      return writeError(res, 428, "send If-None-Match: * to create the page, or If-Match with its ETag to replace it");
    }
    if (tag === undefined) {
      const v = await store.create(slug, body.value);
      if (!v) return writeError(res, 412, "a page with this address exists");
      const done = await rendered(slug);
      log.info("created a page", { slug, published: v.page.published, rendered: done });
      return answer(res, 201, v, done);
    }
    const v = await store.replace(slug, body.value, tag);
    if (!v) return writeError(res, 412, "the page changed since it was loaded");
    const done = await rendered(slug);
    log.info("replaced a page", { slug, published: v.page.published, rendered: done });
    answer(res, 200, v, done);
  }

  async function route(req: IncomingMessage, res: ServerResponse, url: URL): Promise<void> {
    const method = req.method ?? "";
    const path = url.pathname;
    const m = PUBLISHED.exec(path);
    // Published pages are public: no token is read, so the answer is the
    // same for everyone.
    if (m && (method === "GET" || method === "HEAD")) return published(res, m[1]!);
    if (path === "/published" && (method === "GET" || method === "HEAD")) return publishedList(res, url.searchParams);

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
    const o = ONE.exec(path);
    if (o) return one(req, res, method, o[1]!);
    const rr = RENDER.exec(path);
    if (rr) {
      if (method !== "POST") return writeError(res, 405, "method not allowed", { Allow: "POST" });
      const slug = slugOf(res, rr[1]!);
      if (slug === null) return;
      const body: Rendered = { rendered: await rendered(slug) };
      log.info("asked for a page's render", { slug, rendered: body.rendered });
      return writeJSON(res, 200, body, { "Cache-Control": "no-store" });
    }
    if (m || path === "/published") return writeError(res, 405, "method not allowed", { Allow: "GET, HEAD" });
    writeError(res, 404, "not found");
  }

  return async (req: IncomingMessage, res: ServerResponse): Promise<void> => {
    const url = new URL(req.url ?? "/", "http://service");
    const path = url.pathname;
    try {
      await route(req, res, url);
    } catch (e) {
      if (e instanceof Unavailable) return writeError(res, 503, "the database is unavailable");
      log.error("request failed", { method: req.method, path, error: String(e).split("\n")[0] });
      if (!res.headersSent) writeError(res, 500, "internal error");
    }
  };
}
