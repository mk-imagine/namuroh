// The server-side entry, built by `vite build --ssr`: the same components as
// the browser's, rendered to HTML at build time. #195's renderer would do
// this at publish time, for each page.
import prerender, { locationStub } from "preact-iso/prerender";
import { App } from "./app";

export async function render(url: string): Promise<string> {
  locationStub(url);
  const { html } = await prerender(<App />);
  return html;
}
