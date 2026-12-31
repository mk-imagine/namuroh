# ADR 0024: Quake watch's screen, its map and its states

**Status:** Accepted (2026-12-20). Proposed the same day. **Revised 2026-12-31** (proposed and accepted the same day): the screen, and later its embeds, carry no notice (#200).
**Spike:** quakes-screen. Static mockups in the site's look, served under the app's CSP.
**Revises:**
- ADR 0023: `field.css` gains `select`; `utilities.css` gains the scripts-off switch; `notice.css` gains a disclaimer and a warning; `markdown.css` is scoped so it stops at a demonstration's slot.
- ADR 0019: the shape of a demonstration placeholder's options, for later.

**Contract:** `contracts/quakes`. `Quake.url` gains `pattern: "^https://"`.
**Issue:** #200.

## Context

Stage 3's second slice shows quake watch at `/quakes`. It has a pre-rendered shell (ADR 0019), with the data loaded in the browser from the public `GET /api/quakes/recent` (ADR 0022). It will be embeddable in pages later. The CSP is `default-src 'self'`: no inline style, and no third-party tiles, fonts or scripts. The styles follow ADR 0023's tokens and layers.

The plan asks for:
- recent quakes, filtered by magnitude and region;
- the notice, since dropped (revision 2026-12-31, #200);
- a shell that reads sensibly with scripts off;
- a screen that, when the service is down or slow, says so, with the data's "as of".

Undecided were:
1. what the list shows;
2. how filters map onto the contract;
3. whether there's a map, and how it ships under the CSP;
4. the loading, scripts-off, empty, error and stale states;
5. the shape of an embed.

## Decision

### 1. The list

One row per quake, newest first:
- **Magnitude:** to one decimal, with its type (`mww`, `ml`), in a near-square block. The fill repeats the number (WCAG 1.4.1): an outline under 4.5, paper with an ink edge for 4.5 to 5.9, and ink from 6. These are existing tokens only, and the seal red stays reserved.
- **Place:** USGS's text, as the link to USGS's event page.
- **Time:** relative ("38 min. ago"), then absolute to the minute, in the visitor's timezone, in `<time datetime>`.
- **Depth:** in kilometers.

Around the list:
- **Above it:** the count, in a polite live region, and "As of", with its age.
- **Below it:** "Data: U.S. Geological Survey" (the credit USGS asks for), and the timezone's name.
- **No notice** (revision 2026-12-31, #200). The screen first carried one, on what the page is for and where official information is. The credit stays, and so does the scripts-off line, with its link to USGS's own list (4).

Layout and paging:
- **Fifty rows a page,** with **Show more** by cursor.
- **Columns:** four aligned through subgrid when the list is at least 38rem wide, two below that. It's a container query, so an embed follows its own width.
- **Units:** kilometers only, and the visitor's timezone only.
- **Navigation:** "Quakes" joins the top bar.

### 2. Filters, with no change to the query contract

- **Region:**
  - 14 named regions, from "Alaska and the Aleutians" to "South and Central Asia";
  - defined in the app as boxes, and sent as the contract's four box parameters;
  - a box may cross the antimeridian, as the contract allows;
  - the chosen box is drawn on the map, so its rough edges show.
- **Magnitude:**
  - a fixed list, from "All (2.5 and up)" to "7 and up";
  - **4.5 and up by default.** USGS reports quakes from 4.5 worldwide; below that, its feed is mostly U.S. quakes, where its networks are dense, and the screen's lead says so.
- **Period:** past day, 7 days or 30 days, sent as `since`:
  - "now" less the period, rounded down to the minute, so repeated requests within a minute share the 60-second cache;
  - "now" is the visitor's clock, corrected by the server's `Date` once one answer has come.
- **The app's URL** holds its own names: `/quakes?region=alaska&min_magnitude=2.5&period=week`.
  - Defaults are left out.
  - A change replaces the history entry.
  - A value that isn't offered falls back to its default, and the status line says so.
  - Caddy serves the shell whatever the query, so such links can be shared.
- **ADR 0008 holds unchanged.** Every number sent comes from a fixed list or a computed JSON number, never from typed text, so the service's strict reader and rule 6 hold: the only integer is `limit`, at most 500. The screen asks for 50.

*Considered:*
- **a `region` enum in the contract,** with the boxes in the service: additive, and one definition for every caller. Worth it when a second caller needs regions.
- **Flinn–Engdahl regions** stored per quake: the most accurate, but it needs a migration, a column and a lookup table.
- **`within_hours`, from 1 to 720:** the server's clock and stable URLs. Additive, if clock skew ever matters.
- **sorting by magnitude:** it changes the cursor and the index.
- **filtering on USGS's place text:** rejected, as it's inconsistent ("CA" against "California", "B.C., MX").

### 3. A first-party map

- **The land:** Natural Earth's 1:110m land (public domain, naturalearthdata.com), from the `world-atlas` package's TopoJSON.
  - **Projection:** equirectangular, from 80°N to 60°S, **centered on the Pacific (150°E)**, so the Ring of Fire is whole. Greenland and the mid-Atlantic are cut at 30°W.
  - **Drawing:** points snapped to a quarter degree, written as relative integer moves: 17,660 bytes with the note of its source, 5,940 gzipped.
  - **The file:** one `<path id="land">`. `tools/quakes-map/` draws it in Docker with pinned packages, and it is committed at `services/app/src/quakes/land.svg`, with its source and license in a comment.
- **How it ships:**
  - the app imports the file with `?no-inline`, so Vite always writes it as a hashed same-origin asset, cached a year;
  - the page refers to it as `<use href="/assets/land-<hash>.svg#land">`, so the stylesheet colors it with tokens, light and dark;
  - neither the JS bundle nor the HTML carries the geometry.
- **Dots:** sized by magnitude, placed with `x = (lon − 150 + 540) mod 360`, `y = 90 − lat` (no library).
  - They use SVG geometry attributes, which the CSP doesn't govern, and classes.
  - A row's dot takes the focus color while its link is hovered or focused, through state, not inline style.
- **Accessibility:** `role="img"`, with a summary naming the count and the largest. The dots take no focus; the list is the accessible equivalent.

### 4. States

- **Loading (the pre-rendered shell):**
  - the heading, the lead, the disabled filters, the map's outline, and placeholder rows that pulse; reduced motion stills them through the existing tokens;
  - the first render in the browser matches the file, and the URL's filters apply in an effect, as the session does.
- **Slow:** after 5 s, the service's own request wait, a line says quake watch is slow to answer.
- **Scripts off:** the same file.
  - `@media (scripting: none)` hides `.needs-script` and shows `.no-script`, which says the list needs JavaScript and links USGS's own list.
  - It's CSS rather than `<noscript>`, so hydration never meets one.
  - A browser without the media feature shows the shell as with scripts on.
- **Empty:**
  - links that widen the filters ("all magnitudes", "the past 30 days", "worldwide");
  - before the first good fetch (no `as_of`): "No data yet".
- **Error:** `role="alert"`, with Try again, and a message per status (no answer, 503, 400, other). No copy is kept in the browser: a fresh visit while the service is down shows the error, with no list.
- **A failed refresh or Show more** keeps the rows shown, with their "as of".
- **Stale:**
  - when the server's `Date` less `as_of` exceeds the contract's 2 hours, a warning above the list says how old the data is;
  - it says the list is the last good copy, and that quakes since then aren't listed;
  - the server's clock decides, not the visitor's, and "ago" times are corrected by the same offset.
- **No polling:** times and the stale check update every minute, and the list is fetched again when the tab returns after 15 minutes away.

### 5. Embedding: the shape, for later

- **Options:** a placeholder's text may carry options named as the screen's URL names them (`quakes region=japan min_magnitude=4.5 limit=5`), parsed by the screen's own reader.
- **The slot:** its pre-rendered slot will carry the scripts-off line, and no notice (revision 2026-12-31, #200).
- **Prose styles stop at the slot,** from now: `markdown.css` is `@scope (main > article, #preview-page) to (.demo)`, and the slot keeps its own margin.

### 6. The contract states what readers rely on

`Quake.url` gains `pattern: "^https://"`:
- the service already refuses a feed with any other URL (`feed.schema.json`);
- its answers are built through the regenerated `QuakeUrl`, which now checks the pattern;
- the app puts the value in an `href` as it is;
- TypeScript's generated type doesn't change.

## Revisions to other ADRs

- **ADR 0023:**
  - `field.css` styles `select` as it styles inputs;
  - `utilities.css` gains `.needs-script` and `.no-script` under `(scripting: none)`;
  - `notice.css` gains `.notice-disclaimer` and `.notice-warning`. The warning is neither `alert` nor `status`, so it's keyed on a class, and its rule is `--color-error-text`, since `--color-seal` is 2.82:1 on the dark surface;
  - `markdown.css` is scoped `to (.demo)`;
  - `layout.css` gives `#quakes` the wide frame, as `#admin` has.
- **ADR 0019:** `/quakes` is a pre-rendered route, as its "Demonstration routes" said. A placeholder may later carry options, in the shape above.

## Evidence

The quakes-screen spike: Chromium 159 in Docker, every file served with the app's CSP as a response header.

| Check | Result |
|---|---|
| CSP, 38 screenshots: 10 states, light and dark, 1280 and 390 | No violation. A negative control, with a `<style>` element and a `style` attribute, got 2 |
| `<use>` to a same-origin SVG file under the CSP | Drawn: bbox 1440 × 542 |
| `(scripting: none)` with JavaScript disabled | Matched: the note shows, and the rest is hidden |
| Reduced motion | The pulse goes from 1.44 s to 0 s, at opacity 1 |
| Keyboard order | The nav, the notice's link, the three filters, then each row |
| 390 px wide | No horizontal scroll; 2 columns |
| Prose styles in an embed, with `markdown.css` scoped | List padding 0, row margin 0 |
| WCAG AA, the new pairs, light and dark | All pass. The tightest are the current dot on land, 3.51 (light), and the under-4.5 block's edge, 4.14 (light). Land against sea is 1.37 (light) and 1.46 (dark), a backdrop with no minimum claimed |

The outline's size in the spike, in bytes, before the note of its source:

| Variant | Raw | gzip | brotli |
|---|---|---|---|
| **1:110m, a quarter degree, relative integers (chosen)** | 17,475 | 5,723 | 5,139 |
| 1:110m, half a degree | 16,463 | 4,322 | 3,879 |
| 1:110m, d3's output at 0.1° | 44,885 | 16,302 | 11,621 |
| 1:50m, 0.1° | 555,743 | 115,663 | 72,940 |

## Consequences

- **The app's build:**
  - `APP_ROUTES` gains `quakes`, which the pages contract already reserves;
  - `/quakes` joins the pre-rendered routes;
  - the build gains `contract-quakes`, in the Dockerfile, both compose services, `images.json` and CI's path filter.
- **A new asset.** The map's file is cached a year with the others. The site isn't compressed today (a separate issue), so it's sent raw, 17.7 KB, on the first visit to `/quakes`.
- **Regions live in the app:** changing one is an app release.
- **The browser test** covers `/quakes` with scripts off (the scripts-off note, no notice, no inline style), and with scripts on (rows from the stand-in feed, and filters that change the request).

## Not established

- Forced-colors mode.
- Safari and Firefox with an external `<use>` and `(scripting: none)`: both are documented as supported, but weren't run.
