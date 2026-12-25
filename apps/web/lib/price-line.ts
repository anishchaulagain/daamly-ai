import type { PricedRow } from "@/lib/api/client";
import { npr } from "@/lib/format";

/**
 * The arithmetic behind the price line: where each seller sits, which round
 * numbers mark the axis, and how a quoted price compares.
 *
 * Kept apart from the component so none of it depends on the browser.
 */

export type Scale = { min: number; max: number; at: (value: number) => number };

/**
 * A scale from a little under the cheapest seller to a little over the
 * dearest. It does not start at zero: position is what is read here, not
 * length, and starting at zero would squeeze every seller into one corner.
 *
 * A quotation stretches the scale by at most half the sellers' own range on
 * either side. One typed with an extra zero would otherwise flatten the
 * sellers into a single dot; past that it is pinned to the edge instead.
 */
export function priceScale(prices: number[], quote: number | null): Scale {
  const low = Math.min(...prices);
  const high = Math.max(...prices);
  const span = high - low || Math.max(high * 0.1, 1);

  let min = low - span * 0.08;
  let max = high + span * 0.08;
  if (quote !== null) {
    min = Math.min(min, Math.max(quote - span * 0.08, low - span * 0.5));
    max = Math.max(max, Math.min(quote + span * 0.08, high + span * 0.5));
  }
  min = Math.max(min, 0);

  return {
    min,
    max,
    at: (value) => Math.min(100, Math.max(0, ((value - min) / (max - min)) * 100)),
  };
}

/** Round prices inside the scale, no more than `count` of them. */
export function priceTicks({ min, max }: Scale, count: number): number[] {
  const rough = (max - min) / count;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((n) => n * power).find((n) => n >= rough) ?? 10 * power;

  const ticks: number[] = [];
  for (let tick = Math.ceil(min / step) * step; tick <= max; tick += step) ticks.push(tick);
  return ticks;
}

/**
 * Which level each dot sits on, so sellers at the same price stack up rather
 * than hide one another. `gap` is a dot's width as a percentage of the line.
 */
export function stackDots(positions: number[], gap: number): number[] {
  const lastOnLevel: number[] = [];
  return positions.map((position) => {
    let level = lastOnLevel.findIndex((last) => position - last >= gap);
    if (level === -1) level = lastOnLevel.length;
    lastOnLevel[level] = position;
    return level;
  });
}

/**
 * Rupees as somebody types them: "92,500", "Rs. 92500", "रु ९२,५००" or
 * "92500.00". Null when there is no price in it.
 */
export function parseRupees(text: string): number | null {
  const ascii = text.replace(/[०-९]/g, (digit) => String(digit.charCodeAt(0) - 0x0966));
  const match = ascii.replace(/,/g, "").match(/\d+(\.\d+)?/);
  if (!match) return null;

  const value = Math.round(Number(match[0]));
  return value > 0 && value < 1e9 ? value : null;
}

/** What a quoted price means against the sellers found, in one or two sentences. */
export function judgeQuote(quote: number, prices: number[], typical: number | null): string {
  const low = Math.min(...prices);
  const cheaper = prices.filter((price) => price < quote).length;

  if (quote < low) {
    return `${npr(low - quote)} below the cheapest seller. Ask about the warranty and the bill before you pay.`;
  }
  if (quote === low) return "The same as the cheapest seller.";

  const above = `${npr(quote - low)} more than the cheapest seller.`;
  if (typical !== null && quote <= typical) return `${above} Still no higher than the typical price.`;
  if (prices.length === 1) return above;
  if (cheaper === prices.length) return `${above} Every seller we found charges less.`;
  return `${above} ${cheaper} of ${prices.length} sellers charge less.`;
}
