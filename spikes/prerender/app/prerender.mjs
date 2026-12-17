// At build time: the app's own routes, rendered into dist/ by the same entry
// the publish-time renderer uses.
//   dist/index.html, dist/quakes/index.html  pre-rendered shells
//   dist/404.html     the not-found page, returned with status 404
//   template.html     Vite's index.html, for the renderer
//   dist/_shell.html  the bare shell, for addresses under /admin/
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { renderDocument } from "./dist-ssr/prerender.js";

// Vite's index.html, before pre-rendering overwrites it: the template the
// renderer fills for each page, kept out of dist/ so it isn't an address.
const template = await readFile("dist/index.html", "utf8");
await writeFile("template.html", template);
await writeFile("dist/_shell.html", template.replace("<!--app-->", "").replace("<!--head-->", ""));

const origin = "https://namuroh.com";
const routes = [
  { url: "/", file: "dist/index.html", title: "Home", origin },
  { url: "/quakes", file: "dist/quakes/index.html", title: "Quake watch", description: "Recent earthquakes, from USGS's public feed.", origin },
  { url: "/404", file: "dist/404.html", title: "Not found", missing: true },
];
for (const r of routes) {
  await mkdir(r.file.slice(0, r.file.lastIndexOf("/")), { recursive: true });
  await writeFile(r.file, await renderDocument(template, r));
  console.log(`pre-rendered ${r.url} -> ${r.file}`);
}
