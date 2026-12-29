// The site's seal (ADR 0023): the drawing seal.tsx renders, and the two
// favicons tools/seal/draw.py writes with it. All three are generated and
// committed, so these check that they are one drawing, the one the ADR
// describes, in the tokens' colors: an edit to one file, or to the seal's
// tokens, without running the generator again fails here.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import { inflateSync } from "node:zlib";
import { CUTS, FIELD, NOTCHES, RINGS, SPECKS } from "../src/seal-drawing.ts";

const read = (path: string) => readFileSync(new URL(path, import.meta.url));
const svg = read("../src/favicon.svg").toString("utf8");
const ico = read("../public/favicon.ico");
const tokens = read("../src/styles/tokens.css").toString("utf8");

// --color-seal and --color-on-seal, light (:root) and dark (the night's).
const [lightCss, darkCss] = tokens.split("@media (prefers-color-scheme: dark)");
const token = (css: string | undefined, name: string) => {
  const found = [...(css ?? "").matchAll(new RegExp(`--color-${name}:\\s*(#[0-9a-f]{6})\\s*;`, "g"))];
  assert.equal(found.length, 1, `--color-${name}`);
  return found[0]![1]!;
};
const LIGHT = { seal: token(lightCss, "seal"), onSeal: token(lightCss, "on-seal") };
const DARK = { seal: token(darkCss, "seal"), onSeal: token(darkCss, "on-seal") };

// Each subpath's points in grid units, from the generator's path data:
// relative m, l, h and v, each with its own numbers, and z.
function subpaths(d: string): [number, number][][] {
  assert.match(d, /^m/);
  assert.equal(d.replace(/m-?\d+ ?-?\d+|l-?\d+ ?-?\d+|[hv]-?\d+|z/g, ""), "", "only m, l, h, v and z");
  const out: [number, number][][] = [];
  let [x, y, sx, sy] = [0, 0, 0, 0];
  for (const [, cmd, args] of d.matchAll(/([mlhvz])([^mlhvz]*)/g)) {
    const [a = 0, b = 0] = args!.match(/-?\d+/g)?.map(Number) ?? [];
    if (cmd === "m") {
      [x, y] = [x + a, y + b];
      [sx, sy] = [x, y];
      out.push([[x, y]]);
    } else if (cmd === "z") {
      [x, y] = [sx, sy]; // after z, the current point is the subpath's start
    } else {
      if (cmd === "l") [x, y] = [x + a, y + b];
      if (cmd === "h") x += a;
      if (cmd === "v") y += a;
      out.at(-1)!.push([x, y]);
    }
  }
  assert.ok(d.endsWith("z"), "each subpath closed");
  return out;
}

describe("the seal's drawing", () => {
  const layers = { FIELD, CUTS, RINGS, NOTCHES };

  it("is closed polygons on the 1000-unit grid", () => {
    for (const [name, d] of Object.entries(layers)) {
      for (const poly of subpaths(d)) {
        assert.ok(poly.length >= 3, name);
        for (const [x, y] of poly) assert.ok(x >= 0 && x <= 1000 && y >= 0 && y <= 1000, `${name} ${x},${y}`);
      }
    }
    for (const [x, y, r] of SPECKS) assert.ok(r > 0 && x - r >= 0 && x + r <= 1000 && y - r >= 0 && y + r <= 1000);
  });

  it("is the ADR's carving: one field, 나무로인's 20 bars, two rings, three breaks, nine bites, sixteen specks", () => {
    assert.equal(subpaths(FIELD).length, 1);
    assert.equal(subpaths(CUTS).length, 20); // 나 4, 무 6, 로 7, 인 3
    assert.equal(subpaths(RINGS).length, 4); // ㅇ and the border, each two edges
    assert.equal(subpaths(NOTCHES).length, 3 + 9);
    assert.equal(SPECKS.length, 16);
  });
});

describe("favicon.svg", () => {
  it("is the same drawing", () => {
    const d = [...svg.matchAll(/ d="([^"]+)"/g)].map((m) => m[1]);
    assert.deepEqual(d, [FIELD, CUTS, RINGS, NOTCHES]);
    assert.match(svg, new RegExp(`<path fill-rule="evenodd" d="${RINGS}"/>`));
    const specks = [...svg.matchAll(/<circle cx="(\d+)" cy="(\d+)" r="(\d+)"\/>/g)].map((m) => m.slice(1).map(Number));
    assert.deepEqual(specks, SPECKS);
  });

  it("has the tokens' colors, the night's under prefers-color-scheme: dark", () => {
    assert.equal(svg.match(new RegExp(`<path class="field" fill="${LIGHT.seal}"`, "g"))?.length, 2);
    assert.match(svg, new RegExp(`<g class="cut" fill="${LIGHT.onSeal}">`));
    const style = svg.match(/<style>(.*)<\/style>/)?.[1];
    assert.equal(style, `@media (prefers-color-scheme:dark){.field{fill:${DARK.seal}}.cut{fill:${DARK.onSeal}}}`);
    assert.equal(svg.match(/fill="#/g)?.length, 3, "no other color");
  });
});

describe("favicon.ico", () => {
  // Each image: [size, PNG].
  const images = () => {
    assert.deepEqual([ico.readUInt16LE(0), ico.readUInt16LE(2)], [0, 1], "an icon file");
    return Array.from({ length: ico.readUInt16LE(4) }, (_, k) => {
      const e = 6 + 16 * k;
      assert.equal(ico[e], ico[e + 1], "square");
      assert.equal(ico.readUInt16LE(e + 6), 32, "32 bits a pixel");
      const offset = ico.readUInt32LE(e + 12);
      return [ico[e]!, ico.subarray(offset, offset + ico.readUInt32LE(e + 8))] as const;
    });
  };

  it("holds the seal at 16, 32 and 48 px, as RGBA PNGs", () => {
    const found = images();
    assert.deepEqual(found.map(([size]) => size), [16, 32, 48]);
    for (const [size, png] of found) {
      assert.deepEqual([...png.subarray(0, 8)], [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], `${size}: a PNG`);
      assert.equal(png.toString("latin1", 12, 16), "IHDR");
      assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20), png[24], png[25]], [size, size, 8, 6], `${size}: RGBA, 8 bits`);
    }
  });

  it("is red with the light --color-seal, and clear past the field's corners", () => {
    const [size, png] = images().at(-1)!;
    let idat = Buffer.alloc(0);
    for (let p = 8; p < png.length; ) {
      const length = png.readUInt32BE(p);
      if (png.toString("latin1", p + 4, p + 8) === "IDAT") idat = Buffer.concat([idat, png.subarray(p + 8, p + 8 + length)]);
      p += 12 + length;
    }
    const raw = inflateSync(idat);
    const stride = 1 + 4 * size;
    const pixel = (x: number, y: number) => {
      assert.equal(raw[y * stride], 0, "no filter");
      const at = y * stride + 1 + 4 * x;
      return [...raw.subarray(at, at + 4)];
    };
    // Between the field's edge and the border ring, halfway down the left.
    const rgb = [1, 3, 5].map((i) => parseInt(LIGHT.seal.slice(i, i + 2), 16));
    assert.deepEqual(pixel(1, size / 2), [...rgb, 255]);
    assert.equal(pixel(0, 0)[3], 0);
  });
});
