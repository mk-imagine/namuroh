/// <reference path="./css.d.ts" />
/// <reference path="./assets.d.ts" />
// The server-side entry, built by `vite build --ssr` into one file with its
// dependencies: the same components as the browser's, rendered into a
// complete HTML document (ADR 0018, ADR 0019). Used at build time
// (prerender.mjs: the app's own routes, the not-found file) and when a page
// is published (render/server.ts, the renderer: each page's file).
import prerender, { locationStub } from "preact-iso/prerender";
import { App } from "./app";
import type { Page } from "./contract/pages";
import { type Initial, PAGE_DATA, PAGE_MISSING } from "./page-data";
import * as home from "./pages/home";
import * as lottery from "./pages/lottery";
import * as me from "./pages/me";
import * as notFound from "./pages/not-found";
import * as quakes from "./pages/quakes";

export type Doc = {
  url: string; // the address the document is rendered at
  title: string;
  description?: string;
  page?: Page; // a published page: embedded as page-data, og:type article
  missing?: boolean; // the not-found file, served for any address
  origin?: string; // the site's origin, https://namuroh.com: the canonical link and og:url
};

// Each route known at build time, and its file under dist/. The admin area
// has none: every address under it is the shell.
export const routes: (Doc & { file: string })[] = [
  { url: "/", file: "dist/index.html", title: home.title, description: home.description },
  { url: "/me", file: "dist/me/index.html", title: me.title },
  // Quake watch's shell (ADR 0024): the list loads in the browser.
  { url: "/quakes", file: "dist/quakes/index.html", title: quakes.title, description: quakes.description },
  // The lottery calculator with its worked example (ADR 0026): the numbers
  // for other choices load in the browser.
  { url: "/lottery", file: "dist/lottery/index.html", title: lottery.title, description: lottery.description },
  // Rendered at an address that isn't a slug, so /:slug shows it at once;
  // its marker tells the app the same at any address.
  { url: "/_404", file: "dist/404.html", title: notFound.title, missing: true },
];

const STYLESHEET = /<link rel="stylesheet"[^>]* href="\/assets\/[^"]+\.css"/;
// A tag with a style attribute, or a style element.
const INLINE_STYLE = /<[a-z][^>]*\sstyle=|<style[\s>]/i;

const esc = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

// The template is Vite's index.html, with <title>namuroh</title>, <!--head-->
// and <!--app--> in it. Every replacement is a function, so a "$&" in a
// page's text is never read as a replacement pattern.
export async function renderDocument(template: string, d: Doc): Promise<string> {
  for (const marker of ["<title>namuroh</title>", "<!--head-->", "<!--app-->"]) {
    if (!template.includes(marker)) throw new Error(`the template lacks ${marker}`);
  }
  // Every file links the site's stylesheet (ADR 0023): Vite's build adds it.
  if (!STYLESHEET.test(template)) throw new Error("the template links no stylesheet");
  locationStub(d.url);
  const initial: Initial = d.page ? { kind: "page", page: d.page } : d.missing ? { kind: "missing", path: d.url } : null;
  const { html } = await prerender(<App initial={{ value: initial, used: false }} />);
  const url = d.origin ? d.origin + d.url : undefined;
  const preview = !d.missing;
  const head = [
    d.description !== undefined && `<meta name="description" content="${esc(d.description)}" />`,
    url && `<link rel="canonical" href="${esc(url)}" />`,
    preview && `<meta property="og:site_name" content="namuroh" />`,
    preview && `<meta property="og:type" content="${d.page ? "article" : "website"}" />`,
    preview && `<meta property="og:title" content="${esc(d.title)}" />`,
    preview && d.description !== undefined && `<meta property="og:description" content="${esc(d.description)}" />`,
    preview && url && `<meta property="og:url" content="${esc(url)}" />`,
    preview && `<meta name="twitter:card" content="summary" />`,
    // Not run, so the CSP allows it; "<" escaped, so the text can't end the
    // element or open a comment.
    d.page && `<script type="application/json" id="${PAGE_DATA}">${JSON.stringify(d.page).replace(/</g, "\\u003c")}</script>`,
    d.missing && `<script type="application/json" id="${PAGE_MISSING}">true</script>`,
  ].filter(Boolean);
  // The CSP refuses inline styles (ADR 0018, ADR 0023): a style attribute,
  // say from Preact's style prop, would be dropped in the browser. Text is
  // escaped, so a page that merely mentions one never matches.
  if (INLINE_STYLE.test(html)) throw new Error(`${d.url} would carry an inline style, which the CSP refuses`);
  return template
    .replace("<title>namuroh</title>", () => `<title>${esc(`${d.title} · namuroh`)}</title>`)
    .replace("<!--head-->", () => head.join("\n    "))
    .replace("<!--app-->", () => html);
}
