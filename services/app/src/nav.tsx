import { useLocation } from "preact-iso";
import { signInHref, signOut } from "./api";
import { Seal } from "./seal";
import { isAdmin, useSession } from "./session";
import "./nav.css";

// The top bar (ADR 0023): the site's name with its seal, and the links, the
// current one marked for assistive technology and the stylesheet alike.
export function Nav() {
  const session = useSession();
  const { url, path } = useLocation();
  const current = (here: boolean) => (here ? ("page" as const) : undefined);
  return (
    <header class="site-header">
      <div class="frame">
        <a class="brand" href="/">
          <Seal />
          namuroh
        </a>
        <nav class="site-nav" aria-label="Site">
          <ul>
            <li>
              <a href="/" aria-current={current(path === "/")}>Home</a>
            </li>
            <li>
              <a id="nav-quakes" href="/quakes" aria-current={current(path === "/quakes")}>Quakes</a>
            </li>
            <li>
              <a id="nav-lottery" href="/lottery" aria-current={current(path === "/lottery")}>Lottery</a>
            </li>
            <li>
              <a id="nav-me" href="/me" aria-current={current(path === "/me")}>Me</a>
            </li>
            {isAdmin(session) && (
              <li>
                <a id="nav-admin" href="/admin" aria-current={current(path === "/admin" || path.startsWith("/admin/"))}>
                  Admin
                </a>
              </li>
            )}
            <li>
              {session.kind === "loading" && <span id="account-loading">…</span>}
              {session.kind === "signed-out" && (
                <a id="sign-in" href={signInHref(url)}>Sign in</a>
              )}
              {session.kind === "failed" && <span id="account-failed">Sign-in is unavailable</span>}
              {session.kind === "signed-in" && (
                // A form, so sign-out still posts before the app has loaded.
                <form
                  id="sign-out-form"
                  method="post"
                  action="/logout"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void signOut();
                  }}
                >
                  <button id="sign-out" type="submit">Sign out</button>
                </form>
              )}
            </li>
          </ul>
        </nav>
      </div>
    </header>
  );
}
