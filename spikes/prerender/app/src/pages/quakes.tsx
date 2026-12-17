import { useEffect, useState } from "preact/hooks";
import { useTitle } from "../title";

// A demonstration's route: its shell (title, description, notice, a loading
// indicator) is pre-rendered when the image is built; the data comes later.
export const title = "Quake watch";
export const description = "Recent earthquakes, from USGS's public feed.";

export function Quakes() {
  useTitle(title);
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  return (
    <section id="quakes">
      <h1>{title}</h1>
      <p class="notice">For demonstration and entertainment purposes only.</p>
      {mounted ? <p id="quakes-mounted">The app would fetch quakes here.</p> : <p class="loading">Loading quakes…</p>}
    </section>
  );
}
