import { Badge } from "@/components/ui/badge";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { Driver, PricedRow } from "@/lib/api/client";
import { cn } from "@/lib/utils";

type PriceDriver = Driver["driver"];

export const DRIVER_LABELS: Record<PriceDriver, string> = {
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

/**
 * Why a price is the price it is. The tooltip quotes the seller's own words,
 * so "Grey import" is something to check against the listing, not a claim to
 * take on trust.
 */
export function DriverBadge({ evidence }: { evidence: Driver }) {
  const tone = DOUBTFUL.has(evidence.driver)
    ? "border-warning/40 text-warning"
    : REASSURING.has(evidence.driver)
      ? "border-success/40 text-success"
      : "text-muted-foreground";

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge variant="outline" className={cn("cursor-default font-normal", tone)}>
          {DRIVER_LABELS[evidence.driver]}
        </Badge>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">The listing says: &ldquo;{evidence.quote}&rdquo;</TooltipContent>
    </Tooltip>
  );
}

/** How sure the matcher is, with its reasons on hover. Shown on every row. */
export function MatchLabel({ row }: { row: PricedRow }) {
  const label =
    row.matchVerdict === "exact"
      ? "Exact"
      : row.matchVerdict === "variant"
        ? "Other config"
        : `${Math.round(row.matchConfidence * 100)}%`;
  const tone =
    row.matchVerdict === "exact"
      ? "text-success"
      : row.matchVerdict === "variant"
        ? "text-warning"
        : "text-muted-foreground";

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className={cn("figures cursor-default whitespace-nowrap", tone)}>{label}</span>
      </TooltipTrigger>
      <TooltipContent className="max-w-72">
        <ul className="space-y-0.5">
          {row.matchReasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      </TooltipContent>
    </Tooltip>
  );
}
