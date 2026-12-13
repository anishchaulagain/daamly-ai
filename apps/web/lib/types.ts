/**
 * The shapes the API will return.
 *
 * Mirrored from the Python dataclasses rather than invented here -- `Match`,
 * `PricedRow`, `PriceSummary` and `Verdict` all exist in `bhau.match` and
 * `bhau.reason`. Keeping the names identical means the eventual generated
 * client replaces this file rather than being mapped onto it.
 */

export type MatchVerdict = "exact" | "likely" | "variant" | "rejected";

export type Condition = "new" | "used" | "refurbished" | "unknown";

export type PriceDriver =
  | "official_warranty"
  | "grey_import"
  | "no_warranty"
  | "used"
  | "refurbished"
  | "vat_bill"
  | "no_bill"
  | "cash_on_delivery"
  | "inside_valley_only"
  | "free_delivery";

export interface DriverEvidence {
  driver: PriceDriver;
  /** The seller's own words, so a badge is checkable rather than asserted. */
  quote: string;
}

export interface PricedRow {
  id: string;
  store: string;
  title: string;
  url: string;
  landedNpr: number;
  deltaVsBestNpr: number;
  condition: Condition;
  shippingKnown: boolean;
  isOutlier: boolean;
  matchVerdict: MatchVerdict;
  matchConfidence: number;
  matchReasons: string[];
  drivers: DriverEvidence[];
}

export interface PriceSummary {
  count: number;
  lowNpr: number | null;
  medianNpr: number | null;
  highNpr: number | null;
  spreadPct: number | null;
}

export interface Verdict {
  recommendation: string;
  spreadExplanation: string;
  caveats: string[];
  cites: string[];
  modelUsed: string | null;
  isGrounded: boolean;
}

export interface Scan {
  id: string;
  product: string;
  observedAt: string;
  /** What the user was quoted, when the upload was a shop quotation. */
  quotedNpr: number | null;
  rows: PricedRow[];
  usedRows: PricedRow[];
  variantRows: PricedRow[];
  undisclosedCount: number;
  summary: PriceSummary;
  verdict: Verdict;
  storesSearched: number;
  storesFailed: number;
  cachedReason: string | null;
}

export interface Allowance {
  spent: number;
  limit: number;
  resetsAt: string;
}
