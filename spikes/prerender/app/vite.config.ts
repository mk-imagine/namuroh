import { defineConfig } from "vite";
import preact from "@preact/preset-vite";

export default defineConfig({
  plugins: [preact()],
  // RELEASE stands in for a new release's code: it changes the script, so
  // its hash, as any code change would.
  define: { __RELEASE__: JSON.stringify(process.env.RELEASE ?? "v1") },
  build: { sourcemap: false },
  // The server-side bundle carries its dependencies, so the renderer's image
  // needs no node_modules.
  ssr: { noExternal: true },
});
