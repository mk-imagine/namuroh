// The server-side entry, built by `vite build --ssr` into one file with its
// dependencies: the same components as the browser's, rendered into a
// complete HTML document. Used at build time (prerender.mjs: the shells) and
// at publish time (render/server.ts: the pages).
import prerender, { locationStub } from "preact-iso/prerender";
import { App } from "./app";
import type { Initial, PageData } from "./page-data";

export type Doc = {
  url: string;
  title: string;
  description?: string;
  page?: PageData;
  missing?: boolean; // the not-found page, served for any address
  origin?: string; // https://namuroh.com, for the canonical and og:url
};

const esc = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

export async function renderDocument(template: string, d: Doc): Promise<string> {
  locationStub(d.url);
  const initial: Initial = d.page ? { kind: "page", page: d.page } : d.missing ? { kind: "missing", path: d.url } : null;
  const { html } = await prerender(<App initial={initial} />);
  const title = `${d.title} · namuroh`;
  const head = [
    d.description !== undefined && `<meta name="description" content="${esc(d.description)}" />`,
    d.origin && `<link rel="canonical" href="${esc(d.origin + d.url)}" />`,
    `<meta property="og:site_name" content="namuroh" />`,
    `<meta property="og:type" content="${d.page ? "article" : "website"}" />`,
    `<meta property="og:title" content="${esc(d.title)}" />`,
    d.description !== undefined && `<meta property="og:description" content="${esc(d.description)}" />`,
    d.origin && `<meta property="og:url" content="${esc(d.origin + d.url)}" />`,
    `<meta name="twitter:card" content="summary" />`,
    // Not run, so the CSP allows it; "<" escaped, so the text can't end the element.
    d.page && `<script type="application/json" id="page-data">${JSON.stringify(d.page).replace(/</g, "\\u003c")}</script>`,
    d.missing && `<script type="application/json" id="page-missing">true</script>`,
  ].filter(Boolean);
  return template
    .replace("<title>namuroh</title>", `<title>${esc(title)}</title>`)
    .replace("<!--head-->", head.join("\n    "))
    .replace("<!--app-->", html);
}
