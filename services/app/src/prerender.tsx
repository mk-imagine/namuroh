// The server-side entry, built by `vite build --ssr`: the same components as
// the browser's, rendered to HTML at build time by prerender.mjs.
import prerender, { locationStub } from "preact-iso/prerender";
import { App } from "./app";
import * as home from "./pages/home";
import * as me from "./pages/me";
import * as notFound from "./pages/not-found";

// Each route known at build time, and its file under dist/. The admin area
// has none: every address under it is the shell.
export const routes: { url: string; file: string; title: string; description?: string }[] = [
  { url: "/", file: "dist/index.html", title: home.title, description: home.description },
  { url: "/me", file: "dist/me/index.html", title: me.title },
  // Rendered at an address that isn't a slug, so /:slug shows it at once.
  { url: "/_404", file: "dist/404.html", title: notFound.title },
];

export async function render(url: string): Promise<string> {
  locationStub(url);
  const { html } = await prerender(<App />);
  return html;
}
