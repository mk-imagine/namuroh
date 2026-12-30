# ADR 0023: The site's look, and how its styles ship

**Status:** Accepted (2026-12-19). Proposed 2026-12-19. **Revised 2026-12-20 by ADR 0024:** `select` in `field.css`, the scripts-off switch in `utilities.css`, a disclaimer and a warning in `notice.css`, the prose styles scoped to stop at a demonstration's slot, and quake watch's wide frame. **Revised 2026-12-29** (proposed and accepted the same day): the seal becomes a carved drawing of 나무로인, inline in the top bar, and the favicon comes from the same drawing. **Revised 2026-12-30 by ADR 0026:** the lottery's wide frame.
**Spike:** site-look. Its tools, stylesheets, the four candidates' tokens and the contrast report (`contrast.json`) are in `spikes/site-look/`; its results are under Evidence below.
**Revises:** ADR 0018 (the CSP: no inline style either) and ADR 0019 (no `style` attribute in a pre-rendered file).
**Issue:** #226.

## Context

The app (`services/app/`, Preact and Vite) ships with no styling. Its pages are pre-rendered (ADR 0019) and must look right with scripts off, and the CSP is `default-src 'self'` (ADR 0018): no `<style>` blocks, no `style` attributes in the HTML, no third-party fonts or origins. #226 asks for one stylesheet shared by the public pages and the admin area, shipped as hashed CSS files built by Vite, with accessible focus states and contrast, and a browser test that the stylesheet loads on a pre-rendered page with scripts off.

It was decided that:
- the foundation must take animation later without a refactor;
- fonts are the system's, with no web fonts;
- light and dark follow `prefers-color-scheme`, with no toggle;
- pages read in a column of about 70ch, the admin editor sits beside its live preview in a wider frame, and the top bar holds the site name and its links;
- the character is technical and precise but warm, drawing on Korean heritage, from two reference paintings: an ink-and-light-color landscape on paper, and a Joseon court painting in malachite and azurite on silk.

The spike built four candidates on one architecture: A "Hanji and ink" (seal red as the only accent), B "Mineral" (malachite and azurite), C "Stone and pine, on manuscript paper", and D, a blend of the three, which was decided on.

## Decision

### The look: candidate D

- **Structure from C:** one interactive color family for links and buttons alike; a thin strip of wongoji (manuscript-paper) squares under the top bar, drawn with CSS gradients; nearly square corners (2px and 4px); a square-cornered seal mark beside the site name. It was 나무 ("tree") set in cinnabar as text; it is now a carved drawing of 나무로인 (revision 2026-12-29, below).
- **Ground from B:** warm silk paper, and ink-brown text.
- **Headings from A:** serif, through the `--font-heading` token.
- **The seal red is the only warm accent:** the seal mark and the focus ring. Links and error notices differ in hue by about 165° (OKLCH), so a link never reads as an error.
- **No imagery and no clip art:** personality through color, rules, spacing and the seal.

### The seal (revision 2026-12-29)

- **Four characters, 나무로인:** the site's name, 나무로, and 인 (印, "seal"), which completes a seal's four characters as an institution's seal does. Two rows read left to right: 나무 over 로인. The first seal was 나무 alone, set as text.
- **The letterforms:** strokes of one width with square ends, a round ㅇ, and each syllable stretched to fill its quarter. They follow the plain, modern lettering of the national seal rather than folded seal script. They were drawn on a grid for this site: no font or existing design is copied.
- **Paper on red:** the letters and a border ring are cut from a red field, so they show as paper.
- **Carved by hand, once:** each stroke is slightly uneven, with nicked corners. The border has three breaks, stroke edges have nine small bites, and sixteen flecks of paper show in the red. A personal seal is carved, not cast. A generator draws it from a fixed seed, so every build has the same seal.
- **An inline SVG, colored by the tokens:**
  - `seal.tsx` renders it in the brand link, before the name, with `aria-hidden="true"`, as the text seal was;
  - `seal.css` fills the field with `--color-seal` and the cuts with `--color-on-seal`, so the night's values apply, with no `style` attribute;
  - it replaces the text seal and its outline, at the same size, 2.25rem.

  Inline, it arrives with the page, with scripts off too, and the pre-rendered files carry it.
- **The favicon is the same drawing:**
  - `favicon.svg` is a hashed asset linked from `index.html`, so every page and pre-rendered file names it. Its colors are the tokens' values, the night's under `prefers-color-scheme: dark`;
  - `favicon.ico`, at 16, 32 and 48 px, sits at the root for clients that look there without a link. Today they get the not-found page.
- **The generator stays in the repository:** `tools/seal/`, with no dependencies, writes the drawing for `seal.tsx`, `favicon.svg` and `favicon.ico`. Its outputs are committed. Redrawing the seal means running it and reviewing what it writes. CI doesn't run it.

### The palette

Every color keeps the hue of a color sampled from one of the two reference paintings (`spikes/site-look/tools/sample.py`, run in Docker with Pillow). Its lightness and chroma are set in OKLCH so that each pair meets WCAG AA (`tools/palette.py`, which writes `tokens.css`). The paintings are KOGL Type 1. Only their colors are used; no image is used, and none is in the repository. KOGL Type 1 asks for source attribution, which applies if an image is ever shown.

| Sample | Hex | Where |
|---|---|---|
| Silk | `#bca380` | court painting, calligraphy field |
| Ink | `#4c3a24` | court painting, calligraphy |
| Azurite | `#557b89` | court painting, peaks |
| Malachite | `#799673` | court painting, ridges |
| Red cord | `#9f554b` | court painting, the cord on the gold chest; the landscape's seal (`#b58c77`) has faded toward the paper, so the cord stands in for seal red |
| Stone blue-green | `#6a7675` | landscape, rocks (comparison only) |

The tokens:

| Token | Light | Dark (azurite night) | From |
|---|---|---|---|
| `--color-bg` | `#fbf2e6` | `#0f1d22` | silk / azurite |
| `--color-surface` | `#f1e6d7` | `#17282e` | silk / azurite |
| `--color-rule` | `#d3c5b2` | `#2e434b` | silk / azurite |
| `--color-border` | `#627981` | `#668692` | azurite |
| `--color-text` | `#312413` | `#ece3d6` | ink / silk |
| `--color-muted` | `#665849` | `#baafa0` | ink / silk |
| `--color-link` | `#1b6176` | `#8bc8df` | azurite |
| `--color-link-hover` | `#004153` | `#bce2f1` | azurite |
| `--color-accent` (buttons) | `#145569` | `#85c2d8` | azurite |
| `--color-on-accent` | `#fcf8f1` | `#0c181d` | silk / azurite |
| `--color-focus` | `#af3d32` | `#ed8c7f` | red cord |
| `--color-seal` | `#a04035` | `#ad4c41` | red cord |
| `--color-on-seal` | `#faf4ec` | `#f7f1e9` | silk |
| `--color-error-bg` | `#ffe4e0` | `#41211d` | red cord |
| `--color-error-text` | `#6e2921` | `#f6c3bb` | red cord |
| `--color-ok` | `#34582c` | `#a9d1a0` | malachite |

### Links and the night

Two alternatives were compared, side by side, on the same warm paper, and passed the same checks: the landscape's stone blue-green for links and buttons, and a slate night from the landscape's stone. It was decided to keep **azurite for links and buttons, and the azurite night** (the table above). Either alternative would have changed `tokens.css` alone.

### Type

- **Body:** `system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans", "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", sans-serif`.
- **Headings:** `"Iowan Old Style", Charter, "Sitka Text", Cambria, Georgia, "Noto Serif", "DejaVu Serif", "Liberation Serif", "Noto Serif KR", AppleMyungjo, "Nanum Myeongjo", Batang, serif`. The order covers each platform:
  - macOS and iOS: Iowan Old Style, Charter;
  - Windows: Sitka Text, Cambria;
  - both: Georgia;
  - Android and most Linux: Noto Serif;
  - Linux: DejaVu Serif, Liberation Serif;
  - Hangul: Myeongjo serifs;
  - then the generic `serif`.
- **Code:** `ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace`.
- **Sizes:** a modular scale, ratio 1.2, from a fluid base of 16 to 17px.
- **No web fonts:** nothing to self-host, nothing for the CSP to allow, no layout shift.

### Light and dark

`color-scheme: light dark`, and the dark tokens under `@media (prefers-color-scheme: dark)`. There is no toggle.

### Layout

- The site's frame is `min(100% - 2 × gutter, 92rem)`.
- Pages (`main > article`) read in a column of at most `70ch`.
- The admin area (`#admin`) uses the whole frame. The editor and its preview sit in two equal columns from 64rem up, and stack below that.
- The top bar holds the brand (seal and name) and the links, and wraps on narrow screens.

### Architecture: tokens, layers and component stylesheets

- **One tokens file, `tokens.css`,** holds every design decision as a CSS custom property:
  - color (light and dark);
  - space (`--space-1` to `--space-8`);
  - type (stacks, scale, leading);
  - widths;
  - radii, rules and the focus ring;
  - motion: `--duration-fast`, `-medium`, `-slow` and `--ease-standard`, `-enter`, `-exit`;
  - the character of the look: the header rule, the wongoji band and its size, the quote rule.

  Nothing else names a color, a duration or a font.
- **Cascade layers, in one fixed order:** `@layer reset, tokens, base, layout, components, utilities;`.
  - The order statement is the entry stylesheet's first line, and every file wraps its rules in its own layer.
  - The order therefore holds however the files are bundled, and a later layer wins over an earlier one whatever the specificity, so selectors stay simple.
- **A stylesheet per component,** beside its component: `nav.css`, `seal.css`, `prose.css` (the Markdown renderer's output, shared by pages, pre-rendered files and the editor's preview), `button.css`, `field.css`, `notice.css`, `editor.css`. Notices key on the `role="alert"` and `role="status"` the app already sets.
- **Focus:** one `:focus-visible` style for everything: a 3px ring in the seal red, with a 2px gap.
- **For quake watch's screen** (revision 2026-12-20, ADR 0024):
  - `field.css` styles `select` as it styles inputs;
  - `utilities.css` holds the scripts-off switch: `.needs-script` and `.no-script`, under `@media (scripting: none)`. It's CSS rather than `<noscript>`, so hydration never meets one;
  - `notice.css` adds `.notice-disclaimer` and `.notice-warning`, for notices that are neither an alert nor a status. The warning's rule is `--color-error-text`, since `--color-seal` is 2.82:1 on the dark surface;
  - `layout.css` gives `#quakes` the wide frame, as `#admin` has; and `#lottery` (revision 2026-12-30, ADR 0026);
  - the prose styles (`markdown.css` in the app) are scoped `@scope (main > article, #preview-page) to (.demo)`, so they stop at a demonstration's slot, which keeps its own margin.

### Why this allows animation later without a refactor

- **Motion is already tokens.** The one transition today, links and buttons easing their color and the focus ring settling in, reads `--duration-fast` and `--ease-standard`. A later animation reads the same tokens.
- **Reduced motion is one switch.** `@media (prefers-reduced-motion: reduce)` sets the durations to `0ms` inside the tokens layer. Every transition and animation built on them becomes instant with no rule of its own (checked: 0.12s becomes 0s).
- **There is a layer for it.** Keyframes and animation classes go in `components` or a later layer appended to the order statement, with no change to existing files.
- **The CSP allows script-driven styling through the CSSOM.** Under `default-src 'self'`, the spike's browser applied `element.style.setProperty('--x', …)`, `element.style.marginLeft = …` and the Web Animations API (`element.animate`). It refused only `setAttribute('style', …)`, logging one violation. So a demonstration can drive custom properties or animations from script, and the tokens and the CSP stay as they are.
- **What stays forbidden:** a `style` attribute in the HTML. Preact's `style` prop is serialized as a `style` attribute when pre-rendered, so components rendered on the server must not use it. Dynamic styles are set in effects, after hydration, through the CSSOM, or by toggling classes.

### How the styles ship

- **Location:** `src/styles/` holds `index.css` (the layer order and the shared files), `tokens.css`, `reset.css`, `base.css`, `layout.css` and `utilities.css`. Component stylesheets sit beside their components.
- **Entry:** `main.tsx` imports `./styles/index.css` first, so the order statement leads the bundle. Each component imports its own stylesheet.
- **Bundling:** Vite inlines the `@import`s, bundles every stylesheet reachable from the entry into one hashed `assets/index-<hash>.css`, and adds `<link rel="stylesheet">` to the built `index.html`. Same origin, so the CSP allows it.
- **Pre-rendered pages need no change:**
  - `prerender.mjs` and the renderer build every file from that built `index.html` (kept as `template.html`).
  - So every pre-rendered page, the admin shell, the not-found file and each page the renderer publishes links the same stylesheet.
  - A direct visit, a link preview's fetch and the running app look the same.
  - The kept assets of ADR 0019 cover an older release's stylesheet too.
- **Statically imported CSS only.** A stylesheet imported only from a lazily loaded module becomes a chunk that loads through script, so it would be missing with scripts off. If code splitting is ever added, set `build.cssCodeSplit: false`, or import every stylesheet from the entry.
- **The server-side build** drops CSS imports. `src/css.d.ts` declares them for the type checks; `prerender.tsx` references it, so the renderer's check sees it too.
- **`renderDocument` refuses a document** whose template links no stylesheet, or whose HTML has a `style` attribute or a `<style>` element. Escaped text never matches, so a page that merely mentions one renders. Neither the build nor the renderer can write a file that would look unstyled or lose a style to the CSP.
- **No component library:** the needs are small, and each library would have to be checked against the CSP and the bundle size.

### Markup changes the app needs

- **`Nav`:**
  - wrapped in `<header class="site-header"><div class="frame">`, with a brand link (`<a class="brand" href="/">`, holding the seal and the name). The seal was `<span class="seal" aria-hidden="true">`; it is now `<svg class="seal" aria-hidden="true">` (revision 2026-12-29);
  - the links in `<nav class="site-nav" aria-label="Site"><ul>`, replacing the `·` text separators;
  - the current link marked `aria-current="page"`.

  The existing IDs (`nav-me`, `nav-admin`, `sign-in`, `sign-out-form`, `sign-out`) stay.
- **The page editor:** `<div class="editor-layout">` around the form, the delete confirmation and the preview. Today they are siblings among the editor's other elements, so the side-by-side layout needs the wrapper. The confirmation sits under the form, beside the preview.
- **Buttons:** `class="primary"` on the main action (Save, Create), `class="danger"` on Delete and on the confirmation's Delete. The "All pages" paragraph gets `class="breadcrumb"`.

## Evidence

The site-look spike, 2026-12-19, static HTML mirroring the app's markup, in Chromium in Docker:

| Check | Result |
|---|---|
| WCAG AA, D, light and dark: 18 pairs each (text 4.5, borders and focus 3) | All pass. Light: body text 13.6, links 6.3, button text 7.8, focus ring 5.4, input border 4.1. Dark: 13.6, 9.4, 9.2, 7.1, 4.4. Tightest: the seal's text in dark, 4.8 |
| Links against error text, hue | 167° apart (light), 165° (dark) |
| The two compared alternatives (stone links; slate night) | All pairs pass. Stone links 6.8 light; slate night body text 13.8 |
| CSP `default-src 'self'` sent as a response header, every screen of D, light and dark, desktop and mobile | No violation |
| Negative control: a page with `<style>` and a `style` attribute under the same header | 2 violations, so the header was enforced |
| CSSOM custom property, CSSOM style, `element.animate`, under the CSP | Applied |
| `setAttribute('style', …)` under the CSP | Refused, 1 violation |
| `prefers-reduced-motion: reduce` | Transitions 0.12s to 0s |
| Editor below 64rem | One column |

Not shown by the spike:
- **The heading serif on macOS, Windows, iOS or Android:** the browser image has none of Iowan, Charter, Sitka, Cambria, Georgia or Noto Serif, so the screenshots fall back to Liberation Serif.
- **The CSP check ran without Caddy.** The browser intercepted requests and served the files with the header. The browser test in #226 runs against the real server.

The seal, 2026-12-29, in Chromium in Docker:
- **Read at its size:** 나무로인 reads at 36 px in the top bar, light and dark. At 32 and 16 px, as a favicon, it is still a seal, with the letters blurred into their pattern.
- **Three finishes, side by side:** crisp throughout, crisp letters with an uneven edge and border, and fully carved. At the top bar's size they look nearly alike. Fully carved was decided.
- **The drawing's size:** 4.0 KB, 1.8 KB gzipped, as whole numbers on a 1000-unit grid, with points within 1 unit of a straight line dropped. The drawing as first reviewed was 25 KB. Composited on both headers' colors, the two differ by a mean of 1.3 to 2.3 levels of 255 at sizes from 36 to 540 px, and no difference shows at 300 px.
- **Contrast,** with the text seal's colors: the cuts on the field are 5.86 in light and 4.81 in dark; the field is 5.78 against the light header and 3.19 against the dark one.

## Consequences

- One stylesheet of about a dozen small files, bundled into one hashed file: 11.7 kB, 3.2 kB gzipped.
- **The browser test (#226),** `test_stylesheet_with_scripts_off`:
  - with scripts disabled, the home page and a published page (the renderer's file) link `/assets/index-<hash>.css`, which answers 200 as `text/css`, and the computed background of `html` is the `--color-bg` token;
  - the HTML of `/`, `/me`, `/about`, the not-found page and the admin shell carries no `style` attribute and no `<style>` element.

  The existing checks already fail on any console error, CSP violations among them.
- **New components** bring their own stylesheet in the `components` layer, statically imported, using tokens only.
- **Changing the palette, the night or the serif** is a change to `tokens.css` alone.
- **The demonstrations' shells** (quake watch, the lottery) use the same layout and tokens. Their own styling follows these rules.
- **The seal (revision 2026-12-29)** adds about 4 KB to each page's HTML, 1.8 KB gzipped, and the same once to the script bundle. A request for `/favicon.ico` finds a file.

## Open

- Where the brand mark sits on very narrow screens, if the links ever outgrow one wrapped line.
- A print stylesheet.
- A home-screen icon (`apple-touch-icon`) and a web manifest, from the same drawing.
- Forced-colors mode (Windows high contrast): the focus ring and borders use `outline` and `border`, which survive it, but this is untested.
