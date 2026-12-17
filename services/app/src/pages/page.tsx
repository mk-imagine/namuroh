import { useEffect, useState } from "preact/hooks";
import { useRoute } from "preact-iso";
import { getJSON } from "../api";
import type { Page as PageBody } from "../contract/pages";
import { Markdown } from "../markdown";
import { SLUG } from "../routes";
import { useTitle } from "../title";
import { NotFound } from "./not-found";

// A page from the pages service, at /{slug}: public, so no sign-in
// (GET /api/pages/published/{slug}, which the gateway forwards with no token).
// Rendered with the Markdown components the pre-renderer will share (ADR
// 0019). An address that isn't a slug, a reserved one, or one with no
// published page is the not-found page.
//
// Until pages are pre-rendered (Stage 2's third slice), a direct visit gets
// the app's server's not-found file with 404, and the app then fetches the
// page; ADR 0019's embedded page data replaces that fetch.
const IS_SLUG = new RegExp(SLUG);

type State = { kind: "loading" } | { kind: "missing" } | { kind: "failed"; status: number } | { kind: "ok"; page: PageBody };

export function Page() {
  const slug = useRoute().params.slug ?? "";
  const valid = IS_SLUG.test(slug);
  const [state, setState] = useState<State>({ kind: valid ? "loading" : "missing" });
  useEffect(() => {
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
