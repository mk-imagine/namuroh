// The renderer's one call (ADR 0019): POST /render/{slug} on app-render,
// inside the network, after a save or a delete has committed. The renderer
// reads the page back from this service's public read and writes its file,
// or removes it, so the call carries nothing but the slug. A render that
// fails or takes longer than RENDER_TIMEOUT_MS is reported, never thrown: the
// save stands, and the renderer's next rebuild (within 10 minutes) repairs
// the file.
import { log } from "./platform/log.ts";

export interface Renderer {
  // Whether the page's published file is now up to date.
  render(slug: string): Promise<boolean>;
}

export const RENDER_TIMEOUT_MS = 5_000;

export function renderUrlFromEnv(env: NodeJS.ProcessEnv): string {
  const url = env.RENDER_URL ?? "";
  if (!/^https?:\/\/[^/]+$/.test(url)) throw new Error("RENDER_URL is not set to the renderer's origin, such as http://app-render:8080");
  return url;
}

export class HttpRenderer implements Renderer {
  #base: string;
  #timeout: number;

  constructor(base: string, timeoutMs = RENDER_TIMEOUT_MS) {
    this.#base = base;
    this.#timeout = timeoutMs;
  }

  async render(slug: string): Promise<boolean> {
    try {
      const r = await fetch(`${this.#base}/render/${encodeURIComponent(slug)}`, {
        method: "POST",
        signal: AbortSignal.timeout(this.#timeout),
      });
      await r.body?.cancel();
      if (r.ok) return true;
      log.warn("the renderer refused a page", { slug, status: r.status });
    } catch (e) {
      log.warn("the renderer didn't answer", { slug, error: String(e).split("\n")[0] });
    }
    return false;
  }
}
