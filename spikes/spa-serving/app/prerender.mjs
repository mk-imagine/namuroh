// Writes a complete HTML file for each address the app knows at build time,
// into dist/, from Vite's built index.html and the server-side bundle:
//   dist/index.html, dist/hello/index.html, dist/me/index.html  pre-rendered
//   dist/404.html     the not-found page, returned with status 404
//   dist/_shell.html  the bare shell, for addresses under /admin/
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { render } from "./dist-ssr/prerender.js";

const template = await readFile("dist/index.html", "utf8");
await writeFile("dist/_shell.html", template.replace("<!--app-->", "").replace("<!--head-->", ""));

const routes = [
  { url: "/", file: "dist/index.html", title: "Home" },
  { url: "/hello", file: "dist/hello/index.html", title: "Hello", description: "A page pre-rendered at build time." },
  { url: "/me", file: "dist/me/index.html", title: "Me" },
  { url: "/404", file: "dist/404.html", title: "Not found" },
];
const escape = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

for (const r of routes) {
  const head = r.description ? `<meta name="description" content="${escape(r.description)}" />` : "";
  const html = template
    .replace("<title>namuroh</title>", `<title>${escape(r.title)} · namuroh</title>`)
    .replace("<!--head-->", head)
    .replace("<!--app-->", await render(r.url));
  await mkdir(r.file.slice(0, r.file.lastIndexOf("/")), { recursive: true });
  await writeFile(r.file, html);
  console.log(`pre-rendered ${r.url} -> ${r.file}`);
}
