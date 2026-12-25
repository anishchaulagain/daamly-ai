"use client";

import { ExternalLinkIcon, XIcon } from "lucide-react";
import { useId, useState } from "react";
import { PriceLine } from "@/components/price-line";
import type { PricedRow, Scan } from "@/lib/api/client";
import { npr, percent } from "@/lib/format";
import { judgeQuote, parseRupees } from "@/lib/price-line";
import { cn } from "@/lib/utils";

/** The sellers a price can be judged against: listings that look mispriced are left out. */
export function comparable(scan: Scan): PricedRow[] {
  return scan.rows
    .filter((row) => !row.isOutlier)
    .sort((a, b) => a.landedNpr - b.landedNpr);
}

/**
 * The answer to a scan: what the product should cost, who sells it, and how
 * the price the user was quoted compares.
 *
 * The quotation box is filled from the file when it was a quotation, and can
 * be typed over at any time. It is worked out here and sent nowhere.
 */
export function PricePanel({
  scan,
  title,
  activeId,
  onSelect,
  actions,
  className,
}: {
  scan: Scan;
  /** The product's name, or a control to choose between products. */
  title: React.ReactNode;
  activeId: string | null;
  onSelect: (id: string) => void;
  actions?: React.ReactNode;
  className?: string;
}) {
  const input = useId();
  const [typed, setTyped] = useState(scan.quotedNpr === null ? "" : digits(scan.quotedNpr));
  const rows = comparable(scan);
  const quote = parseRupees(typed);
  const active = rows.find((row) => row.id === activeId) ?? rows[0];

  return (
    <section
      aria-label={`Prices for ${scan.product}`}
      className={cn("flex min-w-0 flex-col rounded-xl bg-panel p-5 text-panel-foreground sm:p-7", className)}
    >
      <div className="flex min-w-0 items-start justify-between gap-4">
        <div className="min-w-0 flex-1 text-base text-panel-muted">{title}</div>
        {actions}
      </div>

      {active ? (
        <>
          <Headline scan={scan} rows={rows} />

          {/* One seller is a number, not a comparison, until there is a quote beside it. */}
          {(rows.length > 1 || quote !== null) && (
            <PriceLine
              rows={rows}
              medianNpr={scan.summary.medianNpr}
              quote={quote}
              activeId={active.id}
              onSelect={onSelect}
            />
          )}

          <Seller row={active} alone={rows.length === 1} />

          <div className="mt-5 flex flex-col gap-x-6 gap-y-3 border-t border-panel-line pt-5 sm:flex-row sm:items-center">
            <div className="shrink-0">
              <label htmlFor={input} className="text-sm font-medium">
                What were you quoted?
              </label>
              <div className="mt-1.5 flex h-10 w-full items-center rounded-lg border border-panel-muted/60 bg-panel-raised focus-within:border-panel-foreground focus-within:ring-2 focus-within:ring-panel-foreground/30 sm:w-48">
                <span className="pl-3 text-panel-muted">रु</span>
                <input
                  id={input}
                  inputMode="numeric"
                  autoComplete="off"
                  placeholder={digits(scan.summary.medianNpr ?? active.landedNpr)}
                  value={typed}
                  onChange={(event) => setTyped(event.target.value)}
                  onBlur={() => quote !== null && setTyped(digits(quote))}
                  className="figures h-full min-w-0 flex-1 bg-transparent px-2 text-base outline-none placeholder:text-panel-muted/70"
                />
                {typed && (
                  <button
                    type="button"
                    onClick={() => setTyped("")}
                    className="mr-1 flex size-8 items-center justify-center rounded-md text-panel-muted outline-none hover:text-panel-foreground focus-visible:ring-2 focus-visible:ring-panel-foreground"
                  >
                    <XIcon className="size-4" />
                    <span className="sr-only">Clear the quoted price</span>
                  </button>
                )}
              </div>
            </div>
            <p aria-live="polite" className="max-w-[52ch] text-sm leading-relaxed text-panel-muted sm:pt-6">
              {quote !== null ? (
                <span className="text-panel-foreground">
                  {judgeQuote(
                    quote,
                    rows.map((row) => row.landedNpr),
                    scan.summary.medianNpr,
                  )}
                </span>
              ) : typed ? (
                "Type the price in rupees, for example 92,500."
              ) : (
                "Type a shop’s price to see where it falls among these sellers."
              )}
            </p>
          </div>
        </>
      ) : (
        <div className="mt-1 pb-2">
          <p className="text-3xl font-semibold tracking-tight">No prices found</p>
          <p className="mt-2 max-w-[56ch] text-panel-muted">
            {scan.failureReason
              ? "The scan stopped before it could compare sellers."
              : "No Nepali seller listed this with a price we could read."}
          </p>
        </div>
      )}
    </section>
  );
}

function Headline({ scan, rows }: { scan: Scan; rows: PricedRow[] }) {
  const { lowNpr, highNpr, medianNpr, spreadPct } = scan.summary;
  const only = rows.length === 1;
  const wide = spreadPct !== null && spreadPct > 40;

  return (
    <div className="mt-1">
      <p className="text-3xl leading-tight font-semibold tracking-tight text-balance sm:text-[2.75rem]">
        {only ? "One seller asks" : "Should cost about"} {npr(medianNpr ?? rows[0].landedNpr)}
      </p>
      {!only && lowNpr !== null && highNpr !== null && (
        <p className="mt-2 text-panel-muted">
          {rows.length} sellers ask from {npr(lowNpr)} to {npr(highNpr)}.
          {wide &&
            ` That is a wide spread (${percent(spreadPct)}), so check that a cheap listing is the same product.`}
        </p>
      )}
    </div>
  );
}

/** The selected seller, always shown, so the dots never need a hover to be read. */
function Seller({ row, alone }: { row: PricedRow; alone: boolean }) {
  return (
    <div className="mt-4 flex min-h-14 flex-wrap items-center gap-x-4 gap-y-2 rounded-lg bg-panel-raised px-4 py-2.5">
      <span
        aria-hidden
        className={cn("size-3 shrink-0 rounded-full", row.deltaVsBestNpr === 0 ? "bg-panel-best" : "bg-panel-seller")}
      />
      <div className="min-w-0 flex-1 basis-40">
        <div className="flex items-baseline gap-2">
          <span className="truncate font-semibold">{row.store || "Unknown seller"}</span>
          {row.deltaVsBestNpr === 0 && !alone && <span className="shrink-0 text-xs text-panel-muted">Cheapest</span>}
        </div>
        <div className="truncate text-sm text-panel-muted">{row.title}</div>
      </div>
      <span className="figures text-lg font-semibold">{npr(row.landedNpr)}</span>
      <a
        href={row.url}
        target="_blank"
        rel="noreferrer"
        className="inline-flex h-8 items-center gap-1.5 rounded-md border border-panel-line px-2.5 text-sm outline-none hover:bg-panel focus-visible:ring-2 focus-visible:ring-panel-foreground"
      >
        Open listing
        <ExternalLinkIcon className="size-3.5" />
      </a>
    </div>
  );
}

/** 92500 as "92,500" in Nepali grouping, without the रु the box already shows. */
function digits(amount: number): string {
  return npr(amount).replace(/^रु\s*/, "");
}
