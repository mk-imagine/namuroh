import { useLocation } from "preact-iso";
import { useTitle } from "../title";

// Stands in for the admin area: no file per address, so the app's server
// returns the shell for every path under /admin/.
export function Admin() {
  useTitle("Admin");
  const { path } = useLocation();
  return <h1 id="admin">Admin: {path}</h1>;
}
