// Files imported for their address: Vite writes each as a hashed asset under
// /assets/ and gives its URL; ?no-inline keeps it a file, never a data: URL
// (quake watch's map, ADR 0024). prerender.tsx references this file, so the
// renderer's type check (render/tsconfig.json) sees it too.
declare module "*.svg?no-inline" {
  const url: string;
  export default url;
}
