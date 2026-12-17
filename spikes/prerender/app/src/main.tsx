// The browser's entry. A pre-rendered page carries its data as JSON
// (allowed by the CSP: it isn't run), and the not-found page a marker, so
// the first render matches the HTML without a fetch.
import { hydrate } from "preact-iso";
import { App } from "./app";
import type { Initial, PageData } from "./page-data";

const data = document.getElementById("page-data");
const initial: Initial = data
  ? { kind: "page", page: JSON.parse(data.textContent!) as PageData }
  : document.getElementById("page-missing")
    ? { kind: "missing", path: location.pathname }
    : null;
hydrate(<App initial={initial} />, document.getElementById("app")!);
