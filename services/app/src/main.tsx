// The browser's entry. A pre-rendered file carries preact-iso's isodata
// marker, so the app hydrates the HTML already there; the bare shell has
// none, so the app renders into it. A published page's file also carries the
// page itself, and the not-found file a marker (page-data.ts), so the first
// render matches the HTML with no fetch (ADR 0019).
import { hydrate } from "preact-iso";
import { App } from "./app";
import { readInitial } from "./page-data";

hydrate(<App initial={{ value: readInitial(document), used: false }} />, document.getElementById("app")!);
