// What a pre-rendered document tells the app's first render (ADR 0019): the
// published page it holds, embedded as <script type="application/json"
// id="page-data">, or, in the not-found file, that the address has no page
// (id="page-missing"). main.tsx reads it; the renderer and the build write it
// (prerender.tsx). So the first render matches the HTML with no fetch.
import { createContext } from "preact";
import type { Page } from "./contract/pages";

export type Initial = { kind: "page"; page: Page } | { kind: "missing"; path: string } | null;

// The document's data, for the first render alone. `used` is set by the first
// effect in the browser, so a later move back to the same address fetches the
// page again rather than showing the document's copy. Effects never run
// while pre-rendering, so every render of a document there sees the data.
export type InitialHolder = { value: Initial; used: boolean };

export const InitialPage = createContext<InitialHolder>({ value: null, used: true });

export const PAGE_DATA = "page-data";
export const PAGE_MISSING = "page-missing";

// The document's data, read before hydrating.
export function readInitial(doc: Document): Initial {
  const data = doc.getElementById(PAGE_DATA);
  if (data?.textContent) {
    try {
      return { kind: "page", page: JSON.parse(data.textContent) as Page };
    } catch {
      return null; // a damaged file: the app fetches the page instead
    }
  }
  return doc.getElementById(PAGE_MISSING) ? { kind: "missing", path: doc.location.pathname } : null;
}
