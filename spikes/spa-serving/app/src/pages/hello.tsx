import { useState } from "preact/hooks";
import { useTitle } from "../title";

// Stands in for a page the pages service would publish (#195).
export const title = "Hello";

export function Hello() {
  useTitle(title);
  const [count, setCount] = useState(0);
  return (
    <article>
      <h1 id="hello">Hello, pre-rendered</h1>
      <p>This text is in the HTML file the server returns.</p>
      <button id="count" onClick={() => setCount(count + 1)}>
        clicked {count}
      </button>
      <p>
        <a id="to-me" href="/me">Who am I?</a>
      </p>
    </article>
  );
}
