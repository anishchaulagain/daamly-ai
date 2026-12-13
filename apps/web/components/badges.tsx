import type { Driver, PricedRow } from "@/lib/api/client";

/** The driver names the API can send, taken from the generated schema. */
type PriceDriver = Driver["driver"];

/** The match verdicts the API can send. */
type MatchVerdict = PricedRow["matchVerdict"];

/**
 * Why a price is the price it is.
 *
 * Each badge carries the seller's own words in its tooltip, so "Grey import"
 * is something the reader can check against the listing rather than a claim
 * they have to take from us. Three tones only: reassuring, doubtful, neutral.
 * A badge for every fact in a dozen colours would be decoration.
 */

const LABELS: Record<PriceDriver, string> = {
  official_warranty: "Official warranty",
  grey_import: "Grey import",
  no_warranty: "No warranty",
  used: "Used",
  refurbished: "Refurbished",
  vat_bill: "VAT bill",
  no_bill: "No bill",
  cash_on_delivery: "Cash on delivery",
  inside_valley_only: "Valley only",
  free_delivery: "Free delivery",
};

const DOUBTFUL = new Set<PriceDriver>(["grey_import", "no_warranty", "no_bill", "used"]);
const REASSURING = new Set<PriceDriver>(["official_warranty", "vat_bill"]);

export function DriverBadge({ evidence }: { evidence: Driver }) {
  const { driver, quote } = evidence;

  const tone = DOUBTFUL.has(driver)
    ? "border-rust/30 bg-rust/8 text-rust"
    : REASSURING.has(driver)
      ? "border-verdigris/25 bg-verdigris/8 text-verdigris"
      : "border-rule bg-paper-sunk text-ink-soft";

  return (
    <span
      title={`The listing says: "${quote}"`}
      className={`inline-flex items-center rounded-sm border px-1.5 py-0.5 text-xs ${tone}`}
    >
      {LABELS[driver]}
    </span>
  );
}

/**
 * How sure the matcher is that this listing is the same product.
 *
 * Shown on every row rather than only on doubtful ones. A confidence mark
 * that appears solely when something is wrong teaches people to read its
 * absence as certainty, which is not what absence means.
 */
export function MatchBadge({
  verdict,
  confidence,
  reasons,
}: {
  verdict: MatchVerdict;
  confidence: number;
  reasons: string[];
}) {
  const label =
    verdict === "exact"
      ? "Exact match"
      : verdict === "variant"
        ? "Different configuration"
        : `${Math.round(confidence * 100)}% match`;

  const tone =
    verdict === "exact"
      ? "text-verdigris"
      : verdict === "variant"
        ? "text-rust"
        : "text-ink-faint";

  return (
    <span title={reasons.join(" · ")} className={`text-xs ${tone}`}>
      {label}
    </span>
  );
}

/** A price we do not believe. */
export function OutlierNote() {
  return (
    <span className="text-xs text-rust">
      Price looks wrong — left out of the comparison
    </span>
  );
}
