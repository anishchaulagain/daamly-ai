import { npr } from "@/lib/format";
import type { PricedRow } from "@/lib/api/client";
import { DriverBadge, MatchBadge, OutlierNote } from "./badges";

/**
 * The comparison itself, as a ledger rather than a grid of cards.
 *
 * Rows share one set of columns so prices sit under each other and can be
 * read down in one pass. Cards would give every seller its own box and make
 * the one comparison the page exists for -- how much more is this than the
 * cheapest -- something the reader has to do in their head.
 *
 * Every row carries what made its price: a number with no explanation invites
 * the reader to take the cheapest, and the cheapest is usually cheapest for a
 * reason they would have paid to avoid.
 */
export function PriceTable({
  rows,
  caption,
  rank = "headline",
}: {
  rows: PricedRow[];
  caption?: string;
  /**
   * Whether this table sets the price.
   *
   * Only one table on a page does. Used stock and other configurations are
   * cheaper for reasons that disqualify them, so calling their first row
   * "best price" would recommend a different product -- the exact confusion
   * the separation exists to prevent.
   */
  rank?: "headline" | "aside";
}) {
  if (rows.length === 0) return null;

  return (
    <div>
      {caption && <p className="mb-3 text-sm text-ink-soft">{caption}</p>}

      <ol className="border-t border-rule">
        {rows.map((row) => (
          <Row key={row.id} row={row} rank={rank} />
        ))}
      </ol>
    </div>
  );
}

function Row({ row, rank }: { row: PricedRow; rank: "headline" | "aside" }) {
  const cheapest = row.deltaVsBestNpr === 0 && !row.isOutlier;
  const best = cheapest && rank === "headline";

  return (
    <li
      className={`border-b border-rule py-4 ${row.isOutlier ? "opacity-55" : ""} ${
        best ? "bg-brass/6 -mx-3 px-3" : ""
      }`}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-2">
        <div className="min-w-0 flex-1 basis-80">
          <div className="flex items-baseline gap-2">
            <span className="font-semibold">{row.store}</span>
            {best && <span className="text-xs text-brass">best price</span>}
          </div>

          <a
            href={row.url}
            className="mt-0.5 block max-w-[62ch] text-sm text-ink-soft underline decoration-rule underline-offset-4 hover:decoration-brass"
          >
            {row.title}
          </a>
        </div>

        <div className="text-right">
          <div className="figures text-xl font-semibold">{npr(row.landedNpr)}</div>

          <div className="figures text-sm text-ink-faint">
            {row.isOutlier ? (
              <OutlierNote />
            ) : best ? (
              "the one to beat"
            ) : cheapest ? (
              "cheapest in this group"
            ) : (
              `${npr(row.deltaVsBestNpr)} more`
            )}
          </div>
        </div>
      </div>

      <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-2">
        {row.drivers.map((evidence) => (
          <DriverBadge key={evidence.driver} evidence={evidence} />
        ))}

        {!row.shippingKnown && (
          <span className="text-xs text-ink-faint">
            Delivery not stated, so this total may be low
          </span>
        )}

        <span className="ml-auto">
          <MatchBadge
            verdict={row.matchVerdict}
            confidence={row.matchConfidence}
            reasons={row.matchReasons}
          />
        </span>
      </div>
    </li>
  );
}
