import { type ComponentChildren, Fragment } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { useLocation } from "preact-iso";
import { getJSON } from "../api";
import type { Quake, Quakes as QuakesBody } from "../contract/quakes";
import {
  DEFAULTS,
  type Filters,
  filtersHref,
  MAGNITUDES,
  PERIODS,
  periodOf,
  readFilters,
  recentPath,
  REGIONS,
  regionOf,
} from "../quakes/filters";
import { agoText, timezoneText, whenText } from "../quakes/format";
import { QuakeRow, SkeletonRows } from "../quakes/list";
import { mapLabel, QuakeMap } from "../quakes/map";
import { useTitle } from "../title";
import "../quakes/quakes.css";

// Quake watch's screen (ADR 0024): recent quakes from GET
// /api/quakes/recent (ADR 0022), public, filtered by region, magnitude and
// period, as a list beside a map. The pre-rendered file is the shell: the
// notice, the filters (disabled), the map's outline and placeholder rows;
// with scripts off, a note that the list needs JavaScript. The address's
// filters apply in an effect, so the first render matches the file.
export const title = "Quake watch";
export const description =
  "Recent earthquakes worldwide, from the U.S. Geological Survey's public feed. For demonstration and entertainment purposes only, not for safety decisions.";

const USGS_MAP = "https://earthquake.usgs.gov/earthquakes/map/";
const STALE_MS = 2 * 3_600_000; // the contract: stale when as_of is more than 2 hours old
const SLOW_MS = 5_000; // the service's own wait for the database
const REFRESH_MS = 15 * 60_000; // the feed is read every 15 minutes

interface List {
  quakes: Quake[];
  asOf: string | null;
  next: string | null;
}

type Failure = { failed: number }; // 0: no answer at all

type State =
  | { kind: "loading"; slow: boolean }
  | { kind: "failed"; status: number }
  | { kind: "ok"; list: List; more: "idle" | "loading" | Failure; refresh: Failure | null };

const FILTER_WORDS: Record<string, string> = { region: "region", min_magnitude: "magnitude", period: "period" };

export function Quakes() {
  useTitle(title);
  const { query, route } = useLocation();
  // False in the file and the first render, which match; then the address's
  // filters apply, and the filters are enabled.
  const [ready, setReady] = useState(false);
  const [state, setState] = useState<State>({ kind: "loading", slow: false });
  const [attempt, setAttempt] = useState(0);
  const [current, setCurrent] = useState<string | null>(null);
  // The server's clock less the browser's, from each answer's Date, so "ago"
  // and staleness go by the server's time. A cached answer's Date is up to
  // its 60 seconds old, well inside the 2 hours that matter.
  const offset = useRef(0);
  const serverNow = () => Date.now() + offset.current;
  const [nowMs, setNowMs] = useState(0);
  // Each first-page request's number: an answer to an older one is dropped.
  const seq = useRef(0);
  // The first page's "now", which Show more's requests repeat: a cursor goes
  // back with the same filters, since among them.
  const pageNow = useRef(0);
  const fetchedAt = useRef(0);

  const { filters, unknown } = ready ? readFilters(query) : { filters: DEFAULTS, unknown: [] as string[] };
  const key = filtersHref(filters);

  const load = async (f: Filters, at: number, cursor?: string) => {
    const r = await getJSON<QuakesBody>(recentPath(f, at, cursor));
    if (r.kind !== "ok") return { ok: false as const, status: r.kind === "signed-out" ? 401 : r.status };
    const date = r.date === null ? NaN : Date.parse(r.date);
    if (!Number.isNaN(date)) offset.current = date - Date.now();
    return { ok: true as const, body: r.body };
  };

  // The first page, for the filters shown: in place of what's listed, or,
  // `quietly` (a refresh), keeping it if the answer fails.
  const first = (f: Filters, quietly: boolean) => {
    const mine = ++seq.current;
    const at = serverNow();
    if (!quietly) {
      setState({ kind: "loading", slow: false });
      setTimeout(() => {
        if (seq.current === mine) setState((s) => (s.kind === "loading" ? { kind: "loading", slow: true } : s));
      }, SLOW_MS);
    }
    void load(f, at).then((r) => {
      if (seq.current !== mine) return;
      fetchedAt.current = Date.now();
      setNowMs(serverNow());
      if (r.ok) {
        pageNow.current = at;
        setState({ kind: "ok", list: listOf(r.body), more: "idle", refresh: null });
      } else {
        setState((s) => (quietly && s.kind === "ok" ? { ...s, refresh: { failed: r.status } } : { kind: "failed", status: r.status }));
      }
    });
  };

  useEffect(() => {
    setReady(true);
    return () => {
      seq.current++;
    };
  }, []);

  useEffect(() => {
    if (ready) first(filters, false);
  }, [ready, key, attempt]);

  // "ago" and the stale check, every minute. No polling: the list is asked
  // for again when the tab comes back after 15 minutes away.
  useEffect(() => {
    if (!ready) return;
    const tick = setInterval(() => setNowMs(serverNow()), 60_000);
    const back = () => {
      if (document.visibilityState === "visible" && Date.now() - fetchedAt.current >= REFRESH_MS) first(filters, true);
    };
    document.addEventListener("visibilitychange", back);
    return () => {
      clearInterval(tick);
      document.removeEventListener("visibilitychange", back);
    };
  }, [ready, key]);

  const more = () => {
    if (state.kind !== "ok" || !state.list.next || state.more === "loading") return;
    const mine = seq.current;
    const cursor = state.list.next;
    setState({ ...state, more: "loading" });
    void load(filters, pageNow.current, cursor).then((r) => {
      if (seq.current !== mine) return;
      setNowMs(serverNow());
      setState((s) => {
        if (s.kind !== "ok") return s;
        if (!r.ok) return { ...s, more: { failed: r.status } };
        const list = { quakes: [...s.list.quakes, ...r.body.quakes], asOf: r.body.as_of ?? s.list.asOf, next: r.body.next ?? null };
        return { ...s, list, more: "idle" };
      });
    });
  };

  // A change replaces the history entry; the address alone holds the filters.
  const change = (name: keyof Filters) => (e: Event) => {
    route(filtersHref({ ...filters, [name]: (e.currentTarget as HTMLSelectElement).value }), true);
  };

  const box = regionOf(filters.region).box;
  const rows = state.kind === "ok" ? state.list.quakes : null;
  const label = state.kind === "loading" ? "Map: loading." : rows ? mapLabel(rows) : "Map: nothing to show.";
  return (
    <div id="quakes">
      <div class="quakes-head">
        <h1 id="quakes-title">Quake watch</h1>
        <p class="lede">
          Recent earthquakes from the U.S. Geological Survey's public feed, which quake watch reads every 15 minutes and keeps for 30 days.
          The list starts at magnitude 4.5, which USGS reports worldwide; below that, down to 2.5, its feed is mostly quakes in the United
          States.
        </p>
        <p class="notice-disclaimer" id="quakes-notice">
          <span class="notice-label">Notice</span> For demonstration and entertainment purposes only, not for safety decisions. For official
          information, see the <a href={USGS_MAP}>U.S. Geological Survey</a> and your local authorities.
        </p>
      </div>
      <div class="no-script quakes-noscript" id="quakes-noscript">
        <p>
          The list and the map load in your browser, with JavaScript, which is off. The U.S. Geological Survey keeps its own list:{" "}
          <a href={USGS_MAP}>Latest Earthquakes</a>.
        </p>
      </div>
      <form class="quakes-filters needs-script" id="quakes-filters" method="get" action="/quakes" aria-label="Filters" onSubmit={(e) => e.preventDefault()}>
        <Select id="f-region" name="region" label="Region" value={filters.region} disabled={!ready} onChange={change("region")}>
          {REGIONS.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </Select>
        <Select id="f-magnitude" name="min_magnitude" label="Magnitude" value={filters.magnitude} disabled={!ready} onChange={change("magnitude")}>
          {MAGNITUDES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
        </Select>
        <Select id="f-period" name="period" label="Period" value={filters.period} disabled={!ready} onChange={change("period")}>
          {PERIODS.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
        </Select>
      </form>
      <div class="quakes-body needs-script">
        <QuakeMap quakes={rows} box={box} current={current} label={label} />
        <section class="quakes-results" id="quakes-results" aria-labelledby="results-title" aria-busy={state.kind === "loading" ? "true" : undefined}>
          <h2 id="results-title" class="visually-hidden">Recent quakes</h2>
          <Results state={state} filters={filters} unknown={unknown} nowMs={nowMs} onCurrent={setCurrent} onMore={more} onRetry={() => setAttempt((a) => a + 1)} />
        </section>
      </div>
    </div>
  );
}

const listOf = (b: QuakesBody): List => ({ quakes: b.quakes, asOf: b.as_of ?? null, next: b.next ?? null });

function Select(p: { id: string; name: string; label: string; value: string; disabled: boolean; onChange: (e: Event) => void; children: ComponentChildren }) {
  return (
    <p>
      <label for={p.id}>{p.label}</label>
      <select id={p.id} name={p.name} value={p.value} disabled={p.disabled} onChange={p.onChange}>
        {p.children}
      </select>
    </p>
  );
}

const answered = (status: number) => (status ? String(status) : "no answer");

function Results(p: {
  state: State;
  filters: Filters;
  unknown: string[];
  nowMs: number;
  onCurrent: (id: string | null) => void;
  onMore: () => void;
  onRetry: () => void;
}) {
  const { state, filters, nowMs } = p;
  // The address named a filter the lists don't offer: said in the status line.
  const fallback = p.unknown.length
    ? ` The link's ${p.unknown.map((u) => FILTER_WORDS[u]).join(" and ")} isn't one offered here, so the default is used.`
    : "";
  if (state.kind === "loading") {
    return (
      <>
        <p class="quakes-meta">
          <span role="status" id="quakes-count">
            {state.slow ? "Still loading: quake watch is slow to answer…" : "Loading recent quakes…"}
          </span>
        </p>
        <ol class="quake-list">
          <SkeletonRows />
        </ol>
      </>
    );
  }
  if (state.kind === "failed") {
    return (
      <div role="alert" id="quakes-error">
        <p>{failedText(state.status)} There's no list to show.</p>
        {state.status === 400 ? (
          <p>
            Try <a href="/quakes">the default filters</a>.
          </p>
        ) : (
          <button id="quakes-retry" type="button" onClick={p.onRetry}>
            Try again
          </button>
        )}
      </div>
    );
  }
  const { list } = state;
  const n = list.quakes.length;
  const stale = list.asOf !== null && nowMs - Date.parse(list.asOf) > STALE_MS;
  if (n === 0 && list.asOf === null) {
    return (
      <div class="quakes-empty" id="quakes-empty">
        <p>No data yet: quake watch hasn't finished its first read of USGS's feed. It reads it every 15 minutes.</p>
      </div>
    );
  }
  return (
    <>
      {stale && list.asOf && (
        <div class="notice-warning" id="quakes-stale">
          <p>
            <span class="notice-label">Stale</span> Quake watch hasn't had fresh data from USGS for{" "}
            {Math.floor((nowMs - Date.parse(list.asOf)) / 3_600_000)} hours. This is the last good copy, as of {whenText(list.asOf)}: quakes since
            then aren't listed.
          </p>
        </div>
      )}
      {state.refresh && (
        <p role="alert" id="quakes-refresh-error">
          Couldn't refresh the list ({answered(state.refresh.failed)}): it's as it was{list.asOf ? `, as of ${whenText(list.asOf)}` : ""}.
        </p>
      )}
      <p class="quakes-meta">
        <span role="status" id="quakes-count">
          {n === 0 ? "No quakes match" : list.next ? `Showing the latest ${n}` : `Showing ${n} quake${n === 1 ? "" : "s"}`}
          {fallback}
        </span>
        {list.asOf && (
          <span id="quakes-as-of">
            As of <time dateTime={list.asOf}>{whenText(list.asOf)}</time> ({agoText(list.asOf, nowMs)})
          </span>
        )}
      </p>
      {n > 0 ? (
        <ol class="quake-list" id="quake-list">
          {list.quakes.map((q) => <QuakeRow key={q.id} quake={q} nowMs={nowMs} onCurrent={p.onCurrent} />)}
        </ol>
      ) : (
        <Empty filters={filters} />
      )}
      {list.next && (
        <p class="quakes-more">
          <button id="quakes-more" type="button" disabled={state.more === "loading"} onClick={p.onMore}>
            {state.more === "loading" ? "Loading more…" : "Show more"}
          </button>
        </p>
      )}
      {typeof state.more === "object" && (
        <p role="alert" id="quakes-more-error">
          Quake watch didn't send more ({answered(state.more.failed)}). The list above is unchanged; Show more tries again.
        </p>
      )}
      <p class="quakes-credit">
        Data: U.S. Geological Survey, public domain. Times are in your timezone, {timezoneText(new Date(nowMs))}.
      </p>
    </>
  );
}

function failedText(status: number): string {
  if (status === 0) return "Quake watch didn't answer: the site may be unreachable, or the connection is down.";
  if (status === 503) return "Quake watch isn't answering (503): it's busy, or can't reach its data.";
  if (status === 400) return "Quake watch refused these filters (400).";
  return `Quake watch answered ${status}.`;
}

// No quake matches: the filters said in words, and links that widen them.
function Empty({ filters: f }: { filters: Filters }) {
  const region = regionOf(f.region);
  const where = region.box ? `in ${region.name.replace(/^The /, "the ")}` : "worldwide";
  const widen: [string, Filters][] = [];
  if (f.magnitude !== MAGNITUDES[0]!.value) widen.push(["all magnitudes", { ...f, magnitude: MAGNITUDES[0]!.value }]);
  if (f.period !== PERIODS.at(-1)!.id) widen.push(["the past 30 days", { ...f, period: PERIODS.at(-1)!.id }]);
  if (region.box) widen.push(["worldwide", { ...f, region: "" }]);
  return (
    <div class="quakes-empty" id="quakes-empty">
      <p>
        No quakes of magnitude {f.magnitude} or more {where} in the {periodOf(f.period).label.toLowerCase()}.
      </p>
      {widen.length > 0 && (
        <p>
          Try{" "}
          {widen.map(([text, to], i) => (
            <Fragment key={text}>
              {i > 0 && (i === widen.length - 1 ? " or " : ", ")}
              <a href={filtersHref(to)}>{text}</a>
            </Fragment>
          ))}
          .
        </p>
      )}
    </div>
  );
}
