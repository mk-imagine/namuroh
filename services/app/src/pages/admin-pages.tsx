import { useEffect, useState } from "preact/hooks";
import { useLocation } from "preact-iso";
import { call } from "../api";
import type { PageInput, PageList as PageListBody, PageRecord, Rendered } from "../contract/pages";
import { Markdown } from "../markdown";
import { SLUG } from "../routes";
import { useSignedOut } from "../session";
import { useTitle } from "../title";
import "./admin-pages.css";

// Editing pages (Stage 2's second slice): the pages service's /all routes,
// through the gateway, for the admin group. The service decides who may
// (ADR 0007); a 401 sends the visitor home with a notice, as elsewhere.
// Every write is conditional (ADR 0020): the editor keeps the ETag its page
// came with and sends it in If-Match, so a change made in another tab since
// is refused (412), never overwritten unseen; a new page goes with
// If-None-Match: *, so it never replaces one that has its address.

const API = "/api/pages/all";
const MAX_MARKDOWN = 200_000; // the contract's PageInput.markdown.maxLength

// Whether the last save's file was brought up to date (ADR 0019): every save
// and delete is followed by a render, and its answer says how that went. A
// render failure never fails the save; the renderer's rebuild repairs the
// file within 10 minutes, or the editor asks for a render now.
type Render = { slug: string; rendered: boolean; deleted: boolean } | null;

// A new page's editor opens at its own address, a new component: the create's
// render result is handed over here.
let handedOver: Render = null;

function RenderStatus({ render, onRendered }: { render: Render; onRendered: (r: Render) => void }) {
  const signedOut = useSignedOut();
  const { url } = useLocation();
  const [busy, setBusy] = useState(false);
  const [again, setAgain] = useState<string | null>(null);
  if (!render) return null;
  if (render.rendered) {
    return (
      <p id="render-status" class="rendered" role="status">
        {render.deleted ? "Its address answers not found now." : "Rendered: its address shows this version now."}
      </p>
    );
  }
  async function renderNow() {
    if (!render || busy) return;
    setBusy(true);
    setAgain(null);
    const r = await call<Rendered>("POST", `${API}/${encodeURIComponent(render.slug)}/render`);
    setBusy(false);
    if (r.kind === "signed-out") return signedOut(url);
    if (r.kind === "ok" && r.body?.rendered) return onRendered({ ...render, rendered: true });
    setAgain(r.kind === "failed" ? `The pages service answered ${r.status || "nothing"}.` : "Still not rendered.");
  }
  return (
    <div id="render-status" class="not-rendered" role="alert">
      <p>
        {render.deleted ? "Deleted" : "Saved"}, but not rendered: the renderer didn't answer, so /{render.slug}{" "}
        {render.deleted ? "may still show the page" : "shows its old version, or not found"} until it does. It's retried
        within 10 minutes.
      </p>
      <button id="render-again" type="button" disabled={busy} onClick={() => void renderNow()}>
        Render it now
      </button>
      {again && <p id="render-again-result">{again}</p>}
    </div>
  );
}

// What a failed call means here, for the person editing.
function explain(status: number, error: string | null, creating: boolean): string {
  switch (status) {
    case 0:
      return "The pages service didn't answer. Nothing was saved.";
    case 400:
      return `The pages service refused it: ${error ?? "a bad request"}.`;
    case 403:
      return "Not allowed: this account isn't in the admin group.";
    case 404:
      return "There's no such page: it may have been deleted elsewhere.";
    case 412:
      return creating
        ? "A page with this address exists already. Nothing was saved."
        : "This page changed since it was loaded, perhaps in another tab. Nothing was saved: load it again to see the change.";
    case 413:
      return "The page is too large to save.";
    default:
      return `The pages service answered ${status}${error ? `: ${error}` : ""}.`;
  }
}

function when(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

type ListState = { kind: "loading" } | { kind: "failed"; message: string } | { kind: "ok"; list: PageListBody };

export function PageList() {
  useTitle("Pages · Admin");
  const { url } = useLocation();
  const signedOut = useSignedOut();
  const [state, setState] = useState<ListState>({ kind: "loading" });
  useEffect(() => {
    let here = true;
    call<PageListBody>("GET", API).then((r) => {
      if (!here) return;
      if (r.kind === "signed-out") return signedOut(url);
      if (r.kind === "failed") return setState({ kind: "failed", message: explain(r.status, r.error, false) });
      setState({ kind: "ok", list: r.body! });
    });
    return () => {
      here = false;
    };
  }, []);
  return (
    <>
      <h1>Pages</h1>
      <p>
        <a id="new-page" href="/admin/pages/new">New page</a>
      </p>
      {state.kind === "loading" && <p id="pages-loading">Loading…</p>}
      {state.kind === "failed" && (
        <p id="pages-error" role="alert">
          {state.message}
        </p>
      )}
      {state.kind === "ok" && state.list.pages.length === 0 && <p id="pages-empty">No pages yet.</p>}
      {state.kind === "ok" && state.list.pages.length > 0 && (
        <table id="pages-list">
          <caption>Every page, drafts included, by address</caption>
          <thead>
            <tr>
              <th scope="col">Title</th>
              <th scope="col">Address</th>
              <th scope="col">Status</th>
              <th scope="col">Last updated</th>
            </tr>
          </thead>
          <tbody>
            {state.list.pages.map((p) => (
              <tr key={p.slug} data-slug={p.slug}>
                <td>
                  <a class="edit" href={`/admin/pages/edit/${encodeURIComponent(p.slug)}`}>{p.title}</a>
                </td>
                <td>{p.published ? <a href={`/${p.slug}`}>/{p.slug}</a> : `/${p.slug}`}</td>
                <td class="status">{p.published ? "Published" : "Draft"}</td>
                <td>
                  <time dateTime={p.updated_at}>{when(p.updated_at)}</time>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

type EditorState =
  | { kind: "loading" }
  | { kind: "missing"; message: string }
  // etag null: a page not yet created.
  | { kind: "ready"; etag: string | null; saved: PageRecord | null }
  // Deleted, but its file not yet removed.
  | { kind: "deleted"; render: Render };

const EMPTY: PageInput = { title: "", description: "", markdown: "", published: false };

export function PageEditor({ slug }: { slug: string | null }) {
  const creating = slug === null;
  useTitle(creating ? "New page · Admin" : `${slug} · Admin`);
  const { url, route } = useLocation();
  const signedOut = useSignedOut();
  const [state, setState] = useState<EditorState>(creating ? { kind: "ready", etag: null, saved: null } : { kind: "loading" });
  const [newSlug, setNewSlug] = useState("");
  const [fields, setFields] = useState<PageInput>(EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [render, setRender] = useState<Render>(() => {
    const r = handedOver?.slug === slug ? handedOver : null;
    handedOver = null;
    return r;
  });

  async function load() {
    if (creating) return;
    setState({ kind: "loading" });
    setError(null);
    const r = await call<PageRecord>("GET", `${API}/${encodeURIComponent(slug)}`);
    if (r.kind === "signed-out") return signedOut(url);
    if (r.kind === "failed") {
      return setState({ kind: "missing", message: r.status === 404 ? `No page has the address /${slug}.` : explain(r.status, r.error, false) });
    }
    const p = r.body!;
    setFields({ title: p.title, description: p.description, markdown: p.markdown, published: p.published });
    setState({ kind: "ready", etag: r.etag, saved: p });
  }

  useEffect(() => {
    void load();
  }, [slug]);

  async function save(published: boolean) {
    if (state.kind !== "ready" || busy) return;
    const target = creating ? newSlug : slug;
    const body: PageInput = { ...fields, published };
    setBusy(true);
    setError(null);
    setStatus(null);
    setRender(null);
    const r = await call<PageRecord>("PUT", `${API}/${encodeURIComponent(target)}`, {
      body,
      headers: state.etag === null ? { "If-None-Match": "*" } : { "If-Match": state.etag },
    });
    setBusy(false);
    if (r.kind === "signed-out") return signedOut(url);
    if (r.kind === "failed") return setError(explain(r.status, r.error, creating));
    const p = r.body!;
    const rendered: Render = { slug: p.slug, rendered: p.rendered === true, deleted: false };
    if (creating) {
      handedOver = rendered;
      return route(`/admin/pages/edit/${encodeURIComponent(p.slug)}`);
    }
    setRender(rendered);
    const was = state.saved?.published;
    setFields({ title: p.title, description: p.description, markdown: p.markdown, published: p.published });
    setState({ kind: "ready", etag: r.etag, saved: p });
    setStatus(p.published && !was ? "Published." : !p.published && was ? "Unpublished: it's a draft now." : "Saved.");
  }

  async function remove() {
    if (state.kind !== "ready" || state.etag === null || busy) return;
    setBusy(true);
    setError(null);
    const r = await call<Rendered>("DELETE", `${API}/${encodeURIComponent(slug!)}`, { headers: { "If-Match": state.etag } });
    setBusy(false);
    setConfirming(false);
    if (r.kind === "signed-out") return signedOut(url);
    if (r.kind === "failed") return setError(explain(r.status, r.error, false));
    // Not rendered: the editor stays, to say so and offer a render.
    if (r.body?.rendered !== true) return setState({ kind: "deleted", render: { slug: slug!, rendered: false, deleted: true } });
    route("/admin/pages");
  }

  if (state.kind === "loading") return <p id="editor-loading">Loading…</p>;
  if (state.kind === "deleted") {
    return (
      <>
        <p id="editor-deleted">/{slug} is deleted.</p>
        <RenderStatus render={state.render} onRendered={(r) => setState({ kind: "deleted", render: r })} />
        <p class="breadcrumb">
          <a href="/admin/pages">All pages</a>
        </p>
      </>
    );
  }
  if (state.kind === "missing") {
    return (
      <>
        <p id="editor-missing" role="alert">
          {state.message}
        </p>
        <p class="breadcrumb">
          <a href="/admin/pages">All pages</a>
        </p>
      </>
    );
  }
  const saved = state.saved;
  const characters = [...fields.markdown].length;
  return (
    <>
      <p class="breadcrumb">
        <a href="/admin/pages">All pages</a>
      </p>
      <h1>{creating ? "New page" : `Editing /${slug}`}</h1>
      {saved && (
        <p id="editor-state">
          <span id="page-status">{saved.published ? "Published" : "Draft"}</span>, last updated{" "}
          <time dateTime={saved.updated_at}>{when(saved.updated_at)}</time>
          {saved.published && (
            <>
              {" · "}
              <a id="view-page" href={`/${saved.slug}`}>View /{saved.slug}</a>
            </>
          )}
        </p>
      )}
      {error && (
        <div id="editor-error" role="alert">
          <p>{error}</p>
          {!creating && error.startsWith("This page changed") && (
            <button id="reload" type="button" onClick={() => void load()}>
              Load it again, dropping these edits
            </button>
          )}
        </div>
      )}
      {status && (
        <p id="editor-saved" role="status">
          {status}
        </p>
      )}
      <RenderStatus render={render} onRendered={setRender} />
      {/* The form beside its preview, stacked on narrow screens (ADR 0023). */}
      <div class="editor-layout">
        <form
          id="editor"
          onSubmit={(e) => {
            e.preventDefault();
            void save(fields.published);
          }}
        >
          {creating && (
            <p>
              <label for="page-slug">Address</label>{" "}
              <input
                id="page-slug"
                required
                maxLength={64}
                pattern={SLUG}
                aria-describedby="page-slug-hint"
                value={newSlug}
                onInput={(e) => setNewSlug(e.currentTarget.value)}
              />{" "}
              <span id="page-slug-hint">Lowercase letters, digits and single hyphens: the page is at /address.</span>
            </p>
          )}
          <p>
            <label for="page-title">Title</label>{" "}
            <input id="page-title" required maxLength={200} value={fields.title}
              onInput={(e) => setFields({ ...fields, title: e.currentTarget.value })} />
          </p>
          <p>
            <label for="page-description">Description</label>{" "}
            <input id="page-description" required maxLength={300} size={60} aria-describedby="page-description-hint"
              value={fields.description} onInput={(e) => setFields({ ...fields, description: e.currentTarget.value })} />{" "}
            <span id="page-description-hint">One or two sentences, for link previews and search engines.</span>
          </p>
          <p>
            <label for="page-markdown">Markdown</label>{" "}
            <span id="page-markdown-count">
              {characters.toLocaleString()} of {MAX_MARKDOWN.toLocaleString()} characters
            </span>
          </p>
          <textarea id="page-markdown" required rows={20} cols={80} aria-describedby="page-markdown-count"
            value={fields.markdown} onInput={(e) => setFields({ ...fields, markdown: e.currentTarget.value })} />
          <p>
            <button id="save" class="primary" type="submit" disabled={busy}>
              {creating ? "Create as a draft" : "Save"}
            </button>{" "}
            {!fields.published || creating ? (
              <button id="publish" type="button" disabled={busy} onClick={() => void save(true)}>
                {creating ? "Create and publish" : "Save and publish"}
              </button>
            ) : (
              <button id="unpublish" type="button" disabled={busy} onClick={() => void save(false)}>
                Unpublish
              </button>
            )}{" "}
            {!creating && !confirming && (
              <button id="delete" class="danger" type="button" disabled={busy} onClick={() => setConfirming(true)}>
                Delete…
              </button>
            )}
          </p>
        </form>
        {confirming && (
          <div id="confirm-delete" role="alertdialog" aria-labelledby="confirm-delete-text">
            <p id="confirm-delete-text">Delete /{slug} for good? Anyone reading it will get not found.</p>
            <button id="confirm-delete-yes" class="danger" type="button" disabled={busy} onClick={() => void remove()}>
              Delete
            </button>{" "}
            <button id="confirm-delete-no" type="button" onClick={() => setConfirming(false)}>
              Cancel
            </button>
          </div>
        )}
        <section id="preview" aria-labelledby="preview-heading">
          <h2 id="preview-heading">Preview</h2>
          <article id="preview-page">
            <h1>{fields.title}</h1>
            <Markdown source={fields.markdown} />
          </article>
        </section>
      </div>
    </>
  );
}
