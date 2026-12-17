// The renderer: built from the app's own source, released with the app's
// server, and the only writer of the published files. It holds no page: on
// each call it reads the page from the pages service, so a caller can only
// ask it to bring a file up to date.
//   POST /render/{slug}  the page's file written, or removed if the page is gone
//   POST /rebuild        every published page written, stale files removed
//   GET  /healthz        200 once the first rebuild is done
// Files: $OUT/pages/{slug}.html, and $OUT/assets/, every release's assets kept.
import { constants } from "node:fs";
import { copyFile, mkdir, readdir, readFile, rename, rm, stat, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import type { PageData } from "../src/page-data.ts";

const env = (k: string, d?: string) => {
  const v = process.env[k] ?? d;
  if (v === undefined) throw new Error(`${k} not set`);
  return v;
};
const PAGES_URL = env("PAGES_URL");
const ORIGIN = env("SITE_ORIGIN");
const OUT = env("OUT", "/published");
const DIST = env("DIST", "/app/dist");
const REBUILD_EVERY_S = Number(env("REBUILD_EVERY_S", "600"));
const KEEP_ASSETS_DAYS = Number(env("KEEP_ASSETS_DAYS", "30"));
// A mutation switch for the spike: 0 leaves old releases' assets out.
const KEEP_ASSETS = env("KEEP_ASSETS", "1") === "1";

// The server-side bundle, built from the same commit as the app's server.
const SSR = "../dist-ssr/prerender.js";
const { renderDocument } = (await import(SSR)) as typeof import("../src/prerender.tsx");
const template = await readFile(env("TEMPLATE", "/app/template.html"), "utf8");
const slugDef = JSON.parse(await readFile(env("CONTRACT", "/app/contract.json"), "utf8")).$defs.Slug;
const slugPattern = new RegExp(slugDef.pattern);
const reserved = new Set<string>(slugDef.not.enum);
const validSlug = (s: string) => s.length <= slugDef.maxLength && slugPattern.test(s) && !reserved.has(s);

const log = (msg: string) => console.log(JSON.stringify({ time: new Date().toISOString(), msg }));

// One operation at a time, in arrival order: a publish or delete that lands
// during a rebuild runs after it, so a rebuild's older copy never wins.
let queue: Promise<unknown> = Promise.resolve();
function serial<T>(f: () => Promise<T>): Promise<T> {
  const r = queue.then(f);
  queue = r.catch(() => {});
  return r;
}

async function getPages(path: string): Promise<Response> {
  return fetch(`${PAGES_URL}${path}`, { headers: { Accept: "application/json" }, signal: AbortSignal.timeout(5000) });
}

const pageFile = (slug: string) => `${OUT}/pages/${slug}.html`;

async function writePage(p: PageData) {
  const html = await renderDocument(template, {
    url: `/${p.slug}`,
    title: p.title,
    description: p.description,
    page: p,
    origin: ORIGIN,
  });
  // Written beside, then renamed: Caddy never serves half a file.
  await writeFile(`${pageFile(p.slug)}.tmp`, html);
  await rename(`${pageFile(p.slug)}.tmp`, pageFile(p.slug));
}

async function sync(slug: string): Promise<"written" | "removed"> {
  const r = await getPages(`/pages/${slug}`);
  if (r.status === 404) {
    await rm(pageFile(slug), { force: true });
    return "removed";
  }
  if (!r.ok) throw new Error(`pages answered ${r.status}`);
  const p = (await r.json()) as PageData;
  if (p.slug !== slug) throw new Error(`pages answered slug ${p.slug} for ${slug}`);
  await writePage(p);
  return "written";
}

async function rebuild(): Promise<number> {
  await mkdir(`${OUT}/pages`, { recursive: true });
  await mkdir(`${OUT}/assets`, { recursive: true });
  // This release's assets join the kept ones first, so a file names only
  // assets that exist, whichever release wrote it or serves it.
  const current = await readdir(`${DIST}/assets`);
  if (KEEP_ASSETS)
    for (const a of current)
      await copyFile(`${DIST}/assets/${a}`, `${OUT}/assets/${a}`, constants.COPYFILE_EXCL).catch((e) => {
        if (e.code !== "EEXIST") throw e;
      });
  const r = await getPages("/pages");
  if (!r.ok) throw new Error(`pages answered ${r.status}`);
  const pages = (await r.json()) as PageData[];
  const keep = new Set<string>();
  for (const p of pages) {
    if (!validSlug(p.slug)) {
      log(`refused to render reserved or invalid slug ${JSON.stringify(p.slug)}`);
      continue;
    }
    await writePage(p);
    keep.add(`${p.slug}.html`);
  }
  for (const f of await readdir(`${OUT}/pages`))
    if (!keep.has(f)) {
      await rm(`${OUT}/pages/${f}`, { force: true });
      log(`removed stale ${f}`);
    }
  // Only after every file names this release's assets: old releases' assets,
  // past their keeping, go.
  const cutoff = Date.now() - KEEP_ASSETS_DAYS * 86_400_000;
  for (const a of await readdir(`${OUT}/assets`))
    if (!current.includes(a) && (await stat(`${OUT}/assets/${a}`)).mtimeMs < cutoff) await rm(`${OUT}/assets/${a}`);
  return pages.length;
}

let ready = false;
async function rebuildLogged() {
  const n = await serial(rebuild);
  ready = true;
  log(`rebuilt ${n} pages`);
  return n;
}

const send = (res: import("node:http").ServerResponse, status: number, body: unknown) => {
  res.writeHead(status, { "Content-Type": "application/json" }).end(JSON.stringify(body));
};

createServer(async (req, res) => {
  const path = new URL(req.url ?? "/", "http://x").pathname;
  try {
    if (req.method === "GET" && path === "/healthz") return send(res, ready ? 200 : 503, { ready });
    if (req.method === "POST" && path === "/rebuild") return send(res, 200, { pages: await rebuildLogged() });
    const m = /^\/render\/([^/]+)$/.exec(path);
    if (req.method === "POST" && m) {
      const slug = decodeURIComponent(m[1]!);
      if (!validSlug(slug)) return send(res, 422, { error: "reserved or invalid slug" });
      const result = await serial(() => sync(slug));
      log(`${slug}: ${result}`);
      return send(res, 200, { result });
    }
    send(res, 404, { error: "not found" });
  } catch (e) {
    log(`failed: ${req.method} ${path}: ${(e as Error).message}`);
    send(res, 502, { error: "render failed" });
  }
}).listen(8080);

// At start (each deploy, and a rebuilt VM's empty volume): retried until the
// pages service answers. Then on a timer, which repairs any file a failed
// publish-time render left behind.
for (;;) {
  try {
    await rebuildLogged();
    break;
  } catch (e) {
    log(`first rebuild failed, retrying: ${(e as Error).message}`);
    await new Promise((r) => setTimeout(r, 2000));
  }
}
if (REBUILD_EVERY_S > 0)
  setInterval(() => rebuildLogged().catch((e) => log(`rebuild failed: ${(e as Error).message}`)), REBUILD_EVERY_S * 1000);
