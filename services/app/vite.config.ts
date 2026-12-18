import { defineConfig } from "vite";
import preact from "@preact/preset-vite";

export default defineConfig({
  plugins: [preact()],
  build: { sourcemap: false },
  // The server-side bundle carries its dependencies, so the renderer's
  // image (the Dockerfile's render target) needs no node_modules.
  ssr: { noExternal: true },
});
