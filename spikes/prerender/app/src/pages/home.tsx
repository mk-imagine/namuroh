import { useTitle } from "../title";

export const title = "Home";

export function Home() {
  useTitle(title);
  return <h1>Home</h1>;
}
