import { useTitle } from "../title";

export const title = "Not found";

export function NotFound() {
  useTitle(title);
  return <h1 id="not-found">Not found</h1>;
}
