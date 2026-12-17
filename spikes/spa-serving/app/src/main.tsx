// The browser's entry. A pre-rendered file carries preact-iso's isodata
// marker, so the app hydrates the HTML already there; the bare shell has
// none, so the app renders into it.
import { hydrate } from "preact-iso";
import { App } from "./app";

hydrate(<App />, document.getElementById("app")!);
