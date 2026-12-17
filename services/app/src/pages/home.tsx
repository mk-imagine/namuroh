import { useTitle } from "../title";

// A placeholder: the pages service fills the site in (Stage 2).
export const title = "Home";
export const description = "namuroh: a personal site, and services in several languages.";

export function Home() {
  useTitle(title);
  return (
    <article>
      <h1 id="home">namuroh</h1>
      <p>A personal site, and services in several languages. The pages arrive in Stage 2.</p>
    </article>
  );
}
