import { useEffect } from "preact/hooks";
import { useLocation } from "preact-iso";
import { ADMIN_GROUP, useSession, useSignedOut } from "../session";
import { useTitle } from "../title";
import { PageEditor, PageList } from "./admin-pages";

// The admin area: shown to the admin group, from the gateway's /api/session.
// A hint only: each service it calls checks the group itself (ADR 0007).
// No file per address: the app's server returns the shell for every path
// under /admin/. Signed out, the visitor goes home with a notice.
//   /admin                    the area's front page
//   /admin/pages              every page, drafts included
//   /admin/pages/new          a new page
//   /admin/pages/edit/{slug}  one page's editor (under edit/, since a page
//                             may be called new)
export function Admin() {
  useTitle("Admin");
  const session = useSession();
  const { path, url } = useLocation();
  const signedOut = useSignedOut();
  useEffect(() => {
    if (session.kind === "signed-out") signedOut(url);
  }, [session.kind]);
  switch (session.kind) {
    case "loading":
    case "signed-out":
      return <p id="admin-loading">Loading…</p>;
    case "failed":
      return <p id="admin-error">The session check answered {session.status || "nothing"}.</p>;
    case "signed-in":
      if (!session.groups.includes(ADMIN_GROUP)) {
        return <p id="admin-refused">Signed in, but not in the admin group.</p>;
      }
      return <section id="admin">{area(path)}</section>;
  }
}

function area(path: string) {
  const parts = path.replace(/\/+$/, "").split("/").slice(2); // after "/admin"
  if (parts.length === 0) {
    return (
      <>
        <h1>Admin</h1>
        <ul>
          <li>
            <a id="admin-pages" href="/admin/pages">Pages</a>
          </li>
        </ul>
        <p>Users and their groups are edited here later in Stage 2.</p>
      </>
    );
  }
  if (parts[0] === "pages" && parts.length === 1) return <PageList />;
  if (parts[0] === "pages" && parts.length === 2 && parts[1] === "new") return <PageEditor key="" slug={null} />;
  if (parts[0] === "pages" && parts.length === 3 && parts[1] === "edit") {
    let slug: string;
    try {
      slug = decodeURIComponent(parts[2]!);
    } catch {
      slug = parts[2]!; // not percent-encoded right: the service answers 400
    }
    return <PageEditor key={slug} slug={slug} />;
  }
  return <p id="admin-not-found">Nothing in the admin area at {path}.</p>;
}
