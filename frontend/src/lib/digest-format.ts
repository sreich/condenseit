/**
 * Presentation helpers shared by the digest card and detail panel. They mirror
 * `condenseit.digest.format` (site_name, parse_takeaways) so the web UI, Atom
 * feed and digest markdown show the same thing.
 */

import type { DigestItem } from './types';

const STEP_PREFIX_RE = /^\s*(?:step\s+)?\d+\s*[.):]\s+/i;
const BULLET_PREFIX_RE = /^\s*[-*\u2022]\s+/;

/** Site an item belongs to: URL host without `www.`, else the stored source. */
export function siteName(item: Pick<DigestItem, 'url' | 'source'>): string {
  try {
    const host = new URL(item.url).hostname.toLowerCase();
    if (host) return host.replace(/^www\./, '');
  } catch {
    /* no usable URL: fall back to the stored source */
  }
  return (item.source ?? '').trim();
}

export interface ParsedTakeaways {
  /** True when every takeaway was a numbered step (render as <ol>). */
  ordered: boolean;
  points: string[];
}

/** Clean takeaways and detect ordered steps ("1.", "2)", "Step 3:"). */
export function parseTakeaways(
  takeaways: readonly string[] | undefined,
): ParsedTakeaways {
  const points = (takeaways ?? []).map((t) => t.trim()).filter(Boolean);
  const ordered =
    points.length >= 2 && points.every((p) => STEP_PREFIX_RE.test(p));
  const re = ordered ? STEP_PREFIX_RE : BULLET_PREFIX_RE;
  return {
    ordered,
    points: points.map((p) => p.replace(re, '').trim()).filter(Boolean),
  };
}

/**
 * Fill `source_number` for digests stored before the backend wrote it. Same
 * rule as `format.cite`: items in stored order, one number per item with a URL.
 */
export function withSourceNumbers(items: DigestItem[]): DigestItem[] {
  if (items.some((i) => i.source_number !== undefined)) return items;
  let n = 0;
  return items.map((i) => ({
    ...i,
    source_number: i.url?.trim() ? ++n : null,
  }));
}

/** DOM id of a Sources-list entry, the target of the card's `[n]` link. */
export function sourceAnchorId(n: number): string {
  return `source-${n}`;
}
