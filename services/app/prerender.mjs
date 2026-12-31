// Writes a complete HTML file for each route known at build time into dist/,
// from Vite's built index.html and the server-side bundle (ADR 0018), with
// the same function the renderer uses for published pages (ADR 0019):
//   dist/index.html, dist/me/index.html, dist/quakes/index.html,
//   dist/lottery/index.html
//                     each route, pre-rendered
//   dist/404.html     the not-found page, served with status 404
//   dist/_shell.html  the bare shell, for every address under /admin/
//   template.html     Vite's index.html as built, for the renderer, kept out
//                     of dist/ so it isn't an address
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname } from "node:path";
import { renderDocument, routes } from "./dist-ssr/prerender.js";

// Read before dist/index.html is overwritten with the home page.
const template = await readFile("dist/index.html", "utf8");
if (!template.includes("<!--app-->") || !template.includes("<!--head-->")) {
  throw new Error("dist/index.html lacks the <!--app--> or <!--head--> marker");
}
await writeFile("template.html", template);
console.log("template -> template.html");

// No file per admin address, and none indexed.
await writeFile(
  "dist/_shell.html",
  template.replace("<!--app-->", "").replace("<!--head-->", '<meta name="robots" content="noindex" />'),
);
console.log("shell -> dist/_shell.html");

for (const r of routes) {
  await mkdir(dirname(r.file), { recursive: true });
  await writeFile(r.file, await renderDocument(template, r));
  console.log(`pre-rendered ${r.url} -> ${r.file}`);
}
