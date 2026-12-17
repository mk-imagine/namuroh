import { useEffect } from "preact/hooks";
import { useLocation } from "preact-iso";
import { ADMIN_GROUP, useSession, useSignedOut } from "../session";
import { useTitle } from "../title";

// The admin area: shown to the admin group, from the gateway's /api/session.
// A hint only: each service it calls checks the group itself (ADR 0007).
// No file per address: the app's server returns the shell for every path
// under /admin/. Signed out, the visitor goes home with a notice. A
// placeholder until Stage 2's editing.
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
      return (
        <section id="admin">
          <h1>Admin</h1>
          <p id="admin-path">{path}</p>
          <p>Pages, and users and their groups, are edited here from Stage 2.</p>
        </section>
      );
  }
}
