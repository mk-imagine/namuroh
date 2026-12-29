# seal

Draws the site's seal (ADR 0023): 나무로인, the site's name and 인 ("seal"), in plain modern letterforms drawn on a grid for this site, cut as paper from a red field and carved by hand, once. A fixed seed (77) makes each stroke slightly uneven, nicks corners, breaks the border in three places, bites nine stroke edges and leaves sixteen flecks of paper in the red, so every run draws the same seal. Standard library only.

```sh
python3 tools/seal/draw.py
```

It writes three files, each committed:

- **`services/app/src/seal-drawing.ts`**, the drawing `seal.tsx` renders in the top bar: path data on a 1000-unit grid, colored by the tokens through `seal.css`.
- **`services/app/src/favicon.svg`**, the favicon `index.html` links, which Vite hashes: the light tokens' colors, and the night's under `prefers-color-scheme: dark`.
- **`services/app/public/favicon.ico`**, the same in the light colors at 16, 32 and 48 px, for clients that ask for `/favicon.ico` without a link. The script rasterizes it itself: each pixel the mean of 16 × 16 samples, PNG images in an ICO.

The drawing is whole numbers on the grid, with points within 1 unit of a straight line dropped. The favicons copy `--color-seal` and `--color-on-seal` from `tokens.css`. The app's unit tests (`services/app/test/seal.test.ts`) fail if the three files aren't one drawing or don't have the tokens' colors.

**Run it** only to redraw the seal, or after the seal's tokens change, then review what it wrote. CI doesn't run it.
