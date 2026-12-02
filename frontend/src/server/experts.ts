import { createServiceGate, resolveServiceUrl } from '@/server/serviceUrl';

/**
 * WHO IS LOADED IN THE BRAIN (B3, 2026-12-03): the expert keys the Ask Naren service reports
 * from `GET /experts`, for the "Answer from" chips. Before this the chips were a fixed list,
 * and on a Brain without Prateek, "Prateek only" declined with "nothing in Prateek's calls is
 * close enough" when Prateek simply was not there.
 *
 * NEVER THROWS AND NEVER BLOCKS THE PAGE FOR LONG. `null` when the service cannot say -- not
 * configured, unreachable, an older service without the route -- and the page then shows the
 * chips it always did. Asked through the same identity gate as the proxy (`serviceUrl.ts`), so
 * the page can never be pointed at a host that is not the service.
 *
 * A success is kept for CACHE_MS: who is loaded changes only when the service restarts.
 */
const TIMEOUT_MS = 2_000;
export const CACHE_MS = 5 * 60_000;

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

export function createExpertsLookup(
  serviceBase: () => Promise<{ ok: true; base: string } | { ok: false; reason: string }>,
  fetchImpl: Fetch = fetch,
  now: () => number = Date.now,
) {
  let cached: { keys: string[]; at: number } | null = null;
  return async function loadedExperts(): Promise<string[] | null> {
    if (cached && now() - cached.at < CACHE_MS) return cached.keys;
    try {
      const target = await serviceBase();
      if (!target.ok) return null;
      const res = await fetchImpl(`${target.base}/experts`, {
        cache: 'no-store',
        signal: AbortSignal.timeout(TIMEOUT_MS),
      });
      if (res.status !== 200) return null;
      const body = (await res.json()) as { experts?: unknown };
      if (!Array.isArray(body.experts)) return null;
      const keys = body.experts
        .map(e => (e && typeof e === 'object' ? (e as { key?: unknown }).key : undefined))
        .filter((k): k is string => typeof k === 'string');
      if (!keys.length) return null;
      cached = { keys, at: now() };
      return keys;
    } catch {
      return null;
    }
  };
}

let lookup: (() => Promise<string[] | null>) | null = null;

/** The process-wide lookup, built on first use from the same settings as the proxy route. */
export function loadedExperts(): Promise<string[] | null> {
  if (!lookup) {
    const target = resolveServiceUrl(process.env.ASK_NAREN_SERVICE_URL, process.env.ASK_NAREN_ALLOWED_SERVICE_HOSTS);
    lookup = createExpertsLookup(createServiceGate(target));
  }
  return lookup();
}
