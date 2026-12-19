// Stylesheets are imported for their side effect: Vite bundles them, and the
// server-side build drops them (ADR 0023). prerender.tsx references this file,
// so the renderer's type check (render/tsconfig.json) sees it too.
declare module "*.css";
