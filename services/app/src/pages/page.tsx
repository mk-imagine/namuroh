import { useContext, useEffect, useRef, useState } from "preact/hooks";
import { useRoute } from "preact-iso";
import { getJSON } from "../api";
import type { Page as PageBody } from "../contract/pages";
import { Markdown } from "../markdown";
import { type InitialHolder, InitialPage } from "../page-data";
import { SLUG } from "../routes";
import { useTitle } from "../title";
import { NotFound } from "./not-found";

// A page from the pages service, at /{slug}: public, so no sign-in. Rendered
// with the same Markdown components as the renderer's files (ADR 0019). An
// address that isn't a slug, a reserved one, or one with no published page
// is the not-found page.
//
// A direct visit gets the page's pre-rendered file, which carries the page
// itself (page-data.ts), or the not-found file, with its marker: the first
// render takes either, with no fetch. Every later move fetches the page
// (GET /api/pages/published/{slug}, which the gateway forwards with no token).
const IS_SLUG = new RegExp(SLUG);

type State = { kind: "loading" } | { kind: "missing" } | { kind: "failed"; status: number } | { kind: "ok"; page: PageBody };

// The document's own state for this address, if it is the first render.
function fromDocument(h: InitialHolder, slug: string): State | null {
  if (h.used || !h.value) return null;
  if (h.value.kind === "page" && h.value.page.slug === slug) return { kind: "ok", page: h.value.page };
  if (h.value.kind === "missing" && h.value.path === `/${slug}`) return { kind: "missing" };
  return null;
}

export function Page() {
  const slug = useRoute().params.slug ?? "";
  const valid = IS_SLUG.test(slug);
  const holder = useContext(InitialPage);
  const [first] = useState(() => fromDocument(holder, slug));
  const fromFile = useRef(first !== null);
  const [state, setState] = useState<State>(first ?? { kind: valid ? "loading" : "missing" });
  useEffect(() => {
    holder.used = true;
    if (fromFile.current) {
      fromFile.current = false;
      return;
    }
    if (!valid) return setState({ kind: "missing" });
    // An answer that comes after the visitor has moved on is dropped.
    let here = true;
    setState({ kind: "loading" });
    getJSON<PageBody>(`/api/pages/published/${encodeURIComponent(slug)}`).then((r) => {
      if (!here) return;
      if (r.kind === "ok") setState({ kind: "ok", page: r.body });
      else if (r.kind === "failed" && (r.status === 404 || r.status === 400)) setState({ kind: "missing" });
      else setState({ kind: "failed", status: r.kind === "failed" ? r.status : 401 });
    });
    return () => {
      here = false;
    };
  }, [slug]);
  switch (state.kind) {
    case "loading":
      return <p id="page-loading">Loading…</p>;
    case "missing":
      return <NotFound />;
    case "failed":
      return <p id="page-error">{state.status ? `The pages service answered ${state.status}.` : "The pages service didn't answer."}</p>;
    case "ok":
      return <PageView page={state.page} />;
  }
}

function PageView({ page }: { page: PageBody }) {
  useTitle(page.title);
  return (
    <article id="page">
      <h1>{page.title}</h1>
      <Markdown source={page.markdown} />
    </article>
  );
}
