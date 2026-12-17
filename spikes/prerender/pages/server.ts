// Stands in for Stage 2's pages service: published pages in memory, and the
// publish step's call to the renderer. No token, database or contract
// server; the real service has all three.
//   GET    /pages          every published page
//   GET    /pages/{slug}   one, or 404
//   PUT    /pages/{slug}   publish {title, description, markdown}
//   DELETE /pages/{slug}   unpublish
// PUT and DELETE save first, then ask the renderer to bring the file up to
// date, and answer with whether it did: a failed render never fails the save.
import { readFileSync } from "node:fs";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";

type Page = { slug: string; title: string; description: string; markdown: string };

const RENDER_URL = process.env.RENDER_URL ?? "http://render:8080";
const slugDef = JSON.parse(readFileSync("/app/contract.json", "utf8")).$defs.Slug;
const slugPattern = new RegExp(slugDef.pattern);
const reserved = new Set<string>(slugDef.not.enum);
const pages = new Map<string, Page>();

const log = (msg: string) => console.log(JSON.stringify({ time: new Date().toISOString(), msg }));
const send = (res: ServerResponse, status: number, body: unknown) =>
  res.writeHead(status, { "Content-Type": "application/json" }).end(JSON.stringify(body));

async function body(req: IncomingMessage): Promise<unknown> {
  let s = "";
  for await (const c of req) s += c;
  return JSON.parse(s);
}

async function render(slug: string): Promise<boolean> {
  try {
    const r = await fetch(`${RENDER_URL}/render/${slug}`, { method: "POST", signal: AbortSignal.timeout(5000) });
    if (r.ok) return true;
    log(`render ${slug}: renderer answered ${r.status}`);
  } catch (e) {
    log(`render ${slug}: ${(e as Error).message}`);
  }
  return false;
}

createServer(async (req, res) => {
  const path = new URL(req.url ?? "/", "http://x").pathname;
  if (req.method === "GET" && path === "/healthz") return send(res, 200, {});
  if (req.method === "GET" && path === "/pages") return send(res, 200, [...pages.values()]);
  const m = /^\/pages\/([^/]+)$/.exec(path);
  if (!m) return send(res, 404, { error: "not found" });
  const slug = decodeURIComponent(m[1]!);
  switch (req.method) {
    case "GET": {
      const p = pages.get(slug);
      return p ? send(res, 200, p) : send(res, 404, { error: "not found" });
    }
    case "PUT": {
      if (slug.length > slugDef.maxLength || !slugPattern.test(slug))
        return send(res, 400, { error: "invalid slug" });
      if (reserved.has(slug)) return send(res, 400, { error: "reserved slug" });
      let b: Partial<Page>;
      try {
        b = (await body(req)) as Partial<Page>;
      } catch {
        return send(res, 400, { error: "not JSON" });
      }
      if (typeof b.title !== "string" || !b.title || typeof b.description !== "string" || typeof b.markdown !== "string")
        return send(res, 400, { error: "title, description and markdown are required" });
      pages.set(slug, { slug, title: b.title, description: b.description, markdown: b.markdown });
      return send(res, 200, { slug, rendered: await render(slug) });
    }
    case "DELETE": {
      if (!pages.delete(slug)) return send(res, 404, { error: "not found" });
      return send(res, 200, { slug, rendered: await render(slug) });
    }
  }
  send(res, 405, { error: "method not allowed" });
}).listen(8080);
