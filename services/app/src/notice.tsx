import { signInHref } from "./api";
import { useSignedOutNotice } from "./session";
import "./notice.css";

// Shown on the home page after a 401 sent the visitor there, until
// dismissed or the visitor moves on.
export function SignedOutNotice() {
  const { notice, dismiss } = useSignedOutNotice();
  if (notice === null) return null;
  return (
    <p id="signed-out-notice" role="status">
      You've been signed out. <a id="notice-sign-in" href={signInHref(notice)}>Sign in</a>{" "}
      <button id="notice-dismiss" type="button" onClick={dismiss}>Dismiss</button>
    </p>
  );
}
