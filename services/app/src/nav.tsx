import { useLocation } from "preact-iso";
import { signInHref, signOut } from "./api";
import { isAdmin, useSession } from "./session";

export function Nav() {
  const session = useSession();
  const { url } = useLocation();
  return (
    <nav>
      <a href="/">Home</a> · <a id="nav-me" href="/me">Me</a>
      {isAdmin(session) && (
        <>
          {" · "}
          <a id="nav-admin" href="/admin">Admin</a>
        </>
      )}
      {" · "}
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
    </nav>
  );
}
