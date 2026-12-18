// The renderer, app-render (ADR 0019): the app's Dockerfile's render target,
// built from the same commit as the app's server, with the same components
// and template, and the only writer of the published volume. It holds no page
// and no token: on each call it reads the page back from the pages service's
// public reads, so a caller can only ask it to bring a file up to date. On a
// network of its own with the pages service alone (compose.yaml), so nothing
// else can call it.
//   POST /render/{slug}  the page's file written, or removed if it isn't
//                        published: the pages service calls it after each
//                        save and delete commits
//   POST /rebuild        every published page written, other files removed
//   GET  /healthz        200 once the first rebuild is done
//   node render/server.ts healthcheck   exit 0 if /healthz answers 200
// Files: $OUT/pages/{slug}.html, and $OUT/assets/, this release's assets and
// older releases', kept 30 days, so a file written by any release finds its
// script whichever release serves it. Requests run one at a time, in order,
// so a rebuild's older copy never overwrites a newer publish.
import { constants } from "node:fs";
import { copyFile, mkdir, readdir, readFile, rename, rm, stat, utimes, writeFile } from "node:fs/promises";
import { createServer, type ServerResponse } from "node:http";
import type { Page, PublishedList } from "../src/contract/pages.ts";

const PORT = 8080;

if (process.argv[2] === "healthcheck") {
  const r = await fetch(`http://127.0.0.1:${PORT}/healthz`, { signal: AbortSignal.timeout(3_000) }).catch(() => null);
  process.exit(r?.status === 200 ? 0 : 1);
}

const env = (k: string, d?: string) => {
  const v = process.env[k] ?? d;
  if (v === undefined || v === "") throw new Error(`${k} is not set`);
  return v;
};
const PAGES_URL = env("PAGES_URL"); // http://pages:8080, inside the network
const ORIGIN = env("SITE_ORIGIN"); // https://namuroh.com
if (!/^https?:\/\/[^/]+$/.test(ORIGIN)) throw new Error("SITE_ORIGIN must be an origin, such as https://namuroh.com");
const OUT = env("OUT", "/published");
const DIST = env("DIST", "/app/dist");
const REBUILD_EVERY_S = Number(env("REBUILD_EVERY_S", "600"));
const KEEP_ASSETS_DAYS = Number(env("KEEP_ASSETS_DAYS", "30"));
const FETCH_TIMEOUT_MS = 5_000;

// The server-side bundle, built from the same commit as the app's server.
const SSR = "../dist-ssr/prerender.js";
const { renderDocument } = (await import(SSR)) as typeof import("../src/prerender.tsx");
const template = await readFile(env("TEMPLATE", "/app/template.html"), "utf8");
// The pages contract's Slug, as the app's build checked it (check-reserved).
const slugDef = JSON.parse(await readFile(env("CONTRACT", "/app/contract.json"), "utf8")).$defs.Slug;
const slugPattern = new RegExp(slugDef.pattern);
const reserved = new Set<string>(slugDef.not.enum);
const validSlug = (s: string) => s.length <= slugDef.maxLength && slugPattern.test(s) && !reserved.has(s);

const log = (level: string, msg: string, fields: Record<string, unknown> = {}) =>
  process.stdout.write(JSON.stringify({ time: new Date().toISOString(), level, msg, ...fields }) + "\n");

// One operation at a time, in arrival order: a publish or delete that lands
// during a rebuild runs after it, so a rebuild's older copy never wins.
// prerender's location is a global too, so renders can't overlap anyway.
let queue: Promise<unknown> = Promise.resolve();
function serial<T>(f: () => Promise<T>): Promise<T> {
  const r = queue.then(f);
  queue = r.catch(() => {});
  return r;
}

async function pages(path: string): Promise<Response> {
  return fetch(`${PAGES_URL}${path}`, { headers: { Accept: "application/json" }, signal: AbortSignal.timeout(FETCH_TIMEOUT_MS) });
}

const pageFile = (slug: string) => `${OUT}/pages/${slug}.html`;
// What this process wrote, by slug: the page's updated_at. A rebuild skips a
// page whose file it wrote at that version; at start it's empty, so a new
// release re-renders every page with its own template and assets.
const written = new Map<string, string>();

// A page as the pages service's GET /published/{slug} answers it, checked
// enough to render: what it holds is escaped or rendered as text anyway.
function isPage(p: unknown, slug: string): p is Page {
  const x = p as Record<string, unknown>;
  return (
    typeof x === "object" && x !== null && x.slug === slug &&
    ["title", "description", "markdown", "updated_at"].every((k) => typeof x[k] === "string")
  );
}

async function writePage(p: Page): Promise<void> {
  const html = await renderDocument(template, { url: `/${p.slug}`, title: p.title, description: p.description, page: p, origin: ORIGIN });
  // Written beside, then renamed over the old copy: the app's server never
  // serves half a file. A .tmp left by a crash is removed by the next rebuild.
  const tmp = `${pageFile(p.slug)}.tmp`;
  await writeFile(tmp, html, { mode: 0o644 });
  await rename(tmp, pageFile(p.slug));
  written.set(p.slug, p.updated_at);
}

async function remove(slug: string): Promise<void> {
  await rm(pageFile(slug), { force: true });
  written.delete(slug);
}

// The page's file brought up to date: written if it's published, removed if
// the pages service answers 404 (a draft, deleted, never made).
async function sync(slug: string): Promise<"written" | "removed"> {
  const r = await pages(`/published/${slug}`);
  if (r.status === 404) {
    await r.body?.cancel();
    await remove(slug);
    return "removed";
  }
  if (!r.ok) {
    await r.body?.cancel();
    throw new Error(`the pages service answered ${r.status}`);
  }
  const p: unknown = await r.json();
  if (!isPage(p, slug)) throw new Error(`the pages service's answer for ${slug} isn't a page`);
  await writePage(p);
  return "written";
}

// Every published page, a page of the list at a time.
async function listPublished(): Promise<Map<string, string>> {
  const out = new Map<string, string>();
  let after: string | undefined;
  for (;;) {
    const r = await pages(`/published${after ? `?after=${encodeURIComponent(after)}` : ""}`);
    if (!r.ok) {
      await r.body?.cancel();
      throw new Error(`the pages service's list answered ${r.status}`);
    }
    const list = (await r.json()) as PublishedList;
    for (const p of list.pages) out.set(p.slug, p.updated_at);
    if (!list.next) return out;
    if (list.next === after) throw new Error("the pages service's list didn't move on");
    after = list.next;
  }
}

async function rebuild(): Promise<{ pages: number; rendered: number; removed: number }> {
  await mkdir(`${OUT}/pages`, { recursive: true });
  await mkdir(`${OUT}/assets`, { recursive: true });
  // This release's assets join the kept ones first, so every file names
  // only assets that exist, whichever release wrote it or serves it. Each
  // is stamped now: an asset's time is when a release last used it, so the
  // 30 days count from when its release was replaced.
  const current = await readdir(`${DIST}/assets`);
  const now = new Date();
  for (const a of current) {
    await copyFile(`${DIST}/assets/${a}`, `${OUT}/assets/${a}`, constants.COPYFILE_EXCL).catch((e: NodeJS.ErrnoException) => {
      if (e.code !== "EEXIST") throw e;
    });
    await utimes(`${OUT}/assets/${a}`, now, now);
  }
  const published = await listPublished();
  const keep = new Set<string>();
  let rendered = 0;
  for (const [slug, updated] of published) {
    if (!validSlug(slug)) {
      log("WARN", "refused to render a reserved or invalid slug", { slug });
      continue;
    }
    const fresh = written.get(slug) === updated && (await stat(pageFile(slug)).then(() => true, () => false));
    if (!fresh) {
      if ((await sync(slug)) === "removed") continue; // unpublished since the list
      rendered++;
    }
    keep.add(`${slug}.html`);
  }
  // Only now, with every published page's file in place: files for pages
  // no longer published, and anything else, go.
  let removed = 0;
  for (const f of await readdir(`${OUT}/pages`))
    if (!keep.has(f)) {
      await rm(`${OUT}/pages/${f}`, { force: true, recursive: true });
      written.delete(f.replace(/\.html$/, ""));
      removed++;
      log("INFO", "removed a file for no published page", { file: f });
    }
  // And old releases' assets past their keeping, never this release's.
  const cutoff = Date.now() - KEEP_ASSETS_DAYS * 86_400_000;
  for (const a of await readdir(`${OUT}/assets`))
    if (!current.includes(a) && (await stat(`${OUT}/assets/${a}`)).mtimeMs < cutoff) await rm(`${OUT}/assets/${a}`, { force: true });
  return { pages: keep.size, rendered, removed };
}

let ready = false;
async function rebuildLogged() {
  const r = await serial(rebuild);
  ready = true;
  log("INFO", "rebuilt", r);
  return r;
}

const send = (res: ServerResponse, status: number, body: unknown) => {
  res.writeHead(status, { "Content-Type": "application/json" }).end(JSON.stringify(body));
};

createServer(async (req, res) => {
  const path = new URL(req.url ?? "/", "http://renderer").pathname;
  try {
    if (req.method === "GET" && path === "/healthz") return send(res, ready ? 200 : 503, { ready });
    if (req.method === "POST" && path === "/rebuild") return send(res, 200, await rebuildLogged());
    const m = /^\/render\/([^/]+)$/.exec(path);
    if (req.method === "POST" && m) {
      let slug: string;
      try {
        slug = decodeURIComponent(m[1]!);
      } catch {
        return send(res, 422, { error: "not a page's address" });
      }
      if (!validSlug(slug)) return send(res, 422, { error: "reserved or invalid slug" });
      const result = await serial(() => sync(slug));
      log("INFO", "rendered", { slug, result });
      return send(res, 200, { result });
    }
    send(res, 404, { error: "not found" });
  } catch (e) {
    log("WARN", "failed", { method: req.method, path, error: (e as Error).message });
    send(res, 502, { error: "render failed" });
  }
}).listen(PORT, () => log("INFO", "renderer listening", { port: PORT, pages: PAGES_URL, origin: ORIGIN }));

// At start (each deploy, and an empty volume after a VM rebuild or a
// restore): retried until the pages service answers. Then on a timer, which
// repairs any file a failed render at save time left behind.
for (;;) {
  try {
    await rebuildLogged();
    break;
  } catch (e) {
    log("WARN", "the first rebuild failed; retrying", { error: (e as Error).message });
    await new Promise((r) => setTimeout(r, 2_000));
  }
}
if (REBUILD_EVERY_S > 0)
  setInterval(() => void rebuildLogged().catch((e) => log("WARN", "a rebuild failed", { error: (e as Error).message })), REBUILD_EVERY_S * 1_000);

for (const signal of ["SIGTERM", "SIGINT"] as const) process.once(signal, () => process.exit(0));
