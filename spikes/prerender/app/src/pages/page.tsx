import { createContext } from "preact";
import { useRoute } from "preact-iso";
import { useContext, useEffect, useRef, useState } from "preact/hooks";
import { Markdown } from "../markdown";
import type { Initial, PageData } from "../page-data";
import { useTitle } from "../title";
import { NotFound } from "./not-found";

// What the pre-rendered file held (main.tsx reads it), so the first render
// matches the HTML without a fetch.
export const InitialPage = createContext<Initial>(null);

type State = { kind: "loading" } | { kind: "missing" } | { kind: "error"; status: number } | { kind: "ok"; page: PageData };

export function Page() {
  const slug = useRoute().params.slug;
  const initial = useContext(InitialPage);
  const [state, setState] = useState<State>(() =>
    initial?.kind === "page" && initial.page.slug === slug
      ? { kind: "ok", page: initial.page }
      : initial?.kind === "missing" && initial.path === `/${slug}`
        ? { kind: "missing" }
        : { kind: "loading" },
  );
  // The file's own state stands for the first render; every later slug is
  // fetched.
  const fromFile = useRef(state.kind !== "loading");
  useEffect(() => {
    if (fromFile.current) {
      fromFile.current = false;
      return;
    }
    let live = true;
    setState({ kind: "loading" });
    // An in-app move: the page's Markdown, rendered by the same components.
    fetch(`/api/pages/pages/${encodeURIComponent(slug)}`, { headers: { Accept: "application/json" } }).then(
      async (r) => {
        if (!live) return;
        if (r.status === 404) setState({ kind: "missing" });
        else if (!r.ok) setState({ kind: "error", status: r.status });
        else setState({ kind: "ok", page: (await r.json()) as PageData });
      },
      () => live && setState({ kind: "error", status: 0 }),
    );
    return () => {
      live = false;
    };
  }, [slug]);
  switch (state.kind) {
    case "loading":
      return <p class="loading">Loading…</p>;
    case "missing":
      return <NotFound />;
    case "error":
      return <p id="page-error">The pages service answered {state.status}.</p>;
    case "ok":
      return <PageView page={state.page} />;
  }
}

function PageView({ page }: { page: PageData }) {
  useTitle(page.title);
  return (
    <article id="page">
      <h1>{page.title}</h1>
      <Markdown source={page.markdown} />
    </article>
  );
}
