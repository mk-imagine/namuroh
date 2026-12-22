// Writes a Brotli and a gzip copy beside each text file in the folder given
// (dist/, after the pre-render), at each format's highest level: file.br and
// file.gz, which the app's server sends instead of the file to a browser that
// accepts that encoding (its Caddyfile, `precompressed`). These files never
// change once built, so they are compressed once here, at the best ratio,
// and no request pays for it. A copy no smaller than its file isn't written.
// Node's own zlib: no package needed.
import { readdir, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { brotliCompressSync, constants, gzipSync } from "node:zlib";

const TEXT = /\.(html|js|css|svg|json|txt|xml)$/;
const dir = process.argv[2];
if (!dir) throw new Error("usage: node compress.mjs <folder>");

let files = 0;
let raw = 0;
let br = 0;
for (const entry of await readdir(dir, { recursive: true, withFileTypes: true })) {
  if (!entry.isFile() || !TEXT.test(entry.name)) continue;
  const path = join(entry.parentPath, entry.name);
  const body = await readFile(path);
  const copies = {
    br: brotliCompressSync(body, {
      params: {
        [constants.BROTLI_PARAM_MODE]: constants.BROTLI_MODE_TEXT,
        [constants.BROTLI_PARAM_QUALITY]: constants.BROTLI_MAX_QUALITY,
        [constants.BROTLI_PARAM_SIZE_HINT]: body.length,
      },
    }),
    gz: gzipSync(body, { level: constants.Z_BEST_COMPRESSION }),
  };
  for (const [ext, copy] of Object.entries(copies))
    if (copy.length < body.length) await writeFile(`${path}.${ext}`, copy);
  files++;
  raw += body.length;
  br += Math.min(copies.br.length, body.length);
}
console.log(`compressed ${files} files: ${raw} bytes, ${br} as Brotli`);
