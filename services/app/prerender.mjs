// Writes a complete HTML file for each route known at build time into dist/,
// from Vite's built index.html and the server-side bundle (ADR 0018):
//   dist/index.html, dist/me/index.html   each route, pre-rendered
//   dist/404.html     the not-found page, served with status 404
//   dist/_shell.html  the bare shell, for every address under /admin/
// Pages' publish-time files are #195's.
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname } from "node:path";
import { render, routes } from "./dist-ssr/prerender.js";

const escape = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const template = await readFile("dist/index.html", "utf8");
if (!template.includes("<!--app-->") || !template.includes("<!--head-->")) {
  throw new Error("dist/index.html lacks the <!--app--> or <!--head--> marker");
}

// No file per admin address, and none indexed.
await writeFile(
  "dist/_shell.html",
  template.replace("<!--app-->", "").replace("<!--head-->", '<meta name="robots" content="noindex" />'),
);
console.log("shell -> dist/_shell.html");

for (const r of routes) {
  const head = r.description ? `<meta name="description" content="${escape(r.description)}" />` : "";
  const html = template
    .replace("<title>namuroh</title>", `<title>${escape(r.title)} · namuroh</title>`)
    .replace("<!--head-->", head)
    .replace("<!--app-->", await render(r.url));
  await mkdir(dirname(r.file), { recursive: true });
  await writeFile(r.file, html);
  console.log(`pre-rendered ${r.url} -> ${r.file}`);
}
