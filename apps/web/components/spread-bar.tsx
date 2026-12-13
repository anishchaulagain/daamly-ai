import { npr, percent } from "@/lib/format";
import type { PriceSummary } from "@/lib/api/client";

/**
 * The gap between the cheapest and dearest offer for one product.
 *
 * This is the only loud element on the page, and it earns that because it is
 * the thing Bhau actually sells. A 20-40% spread on an identical SKU is the
 * finding; a stat tile reading "33.6%" states the number without showing what
 * it means, and the whole point is that the two ends are a long way apart.
 *
 * The user's own quotation sits on the same axis when there is one, because
 * "you were quoted here" against "the market runs from here to here" is the
 * single most useful thing this product can tell somebody standing in a shop.
 */

/** How close to an end a quotation has to be before it *is* that end. */
const COINCIDENT = 0.02;

export function SpreadBar({
  summary,
  quotedNpr,
}: {
  summary: PriceSummary;
  quotedNpr: number | null;
}) {
  const { lowNpr, highNpr, medianNpr, spreadPct } = summary;

  if (lowNpr === null || highNpr === null) {
    return (
      <p className="text-paper/70">
        No seller stated a price for this, so there is nothing to compare yet.
      </p>
    );
  }

  if (lowNpr === highNpr) {
    return (
      <p className="text-paper/70">
        Every seller is asking <span className="figures text-paper">{npr(lowNpr)}</span>. No
        spread to explain.
      </p>
    );
  }

  // The quotation can sit outside the range we found -- being quoted above
  // every seller is exactly the situation worth knowing about -- so the axis
  // stretches to hold it.
  const floor = Math.min(lowNpr, quotedNpr ?? lowNpr);
  const ceiling = Math.max(highNpr, quotedNpr ?? highNpr);
  const span = ceiling - floor || 1;
  const at = (value: number) => ((value - floor) / span) * 100;

  // A quotation that lands on an end shares that end's position, and two
  // labels stacked on one tick read as a mistake. Worse, it buries the
  // strongest finding the product has: being quoted the dearest price in the
  // market is precisely what someone needs told, so the two markers become
  // one that says it outright.
  const nearLow = quotedNpr !== null && Math.abs(quotedNpr - lowNpr) / span < COINCIDENT;
  const nearHigh = quotedNpr !== null && Math.abs(quotedNpr - highNpr) / span < COINCIDENT;
  const quoteStandsAlone = quotedNpr !== null && !nearLow && !nearHigh;

  const showMedian =
    medianNpr !== null &&
    at(medianNpr) > 12 &&
    at(medianNpr) < 88 &&
    medianNpr !== lowNpr &&
    medianNpr !== highNpr;

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-3">
        <div>
          <div className="figures text-[2.75rem] leading-none font-extrabold tracking-tight text-paper">
            {npr(lowNpr)}
          </div>
          <div className="mt-1.5 text-sm text-paper/60">cheapest of {summary.count} sellers</div>
        </div>

        <div className="text-right">
          <div className="figures text-2xl font-semibold text-brass-bright">
            {spreadPct !== null ? percent(spreadPct) : "—"} apart
          </div>
          <div className="figures mt-1.5 text-sm text-paper/60">
            {npr(highNpr - lowNpr)} between the ends
          </div>
        </div>
      </div>

      <div className="relative mt-9 mb-20">
        {/* A plain rule rather than a track with a fill: nothing here is a
            progress value, both ends are real offers. */}
        <div className="h-px w-full bg-rule-dark" />
        <div className="span-draw absolute inset-x-0 top-0 h-px bg-brass" />

        <Tick
          position={0}
          amount={lowNpr}
          caption="cheapest"
          flagged={nearLow}
        />

        {showMedian && (
          <Tick
            position={at(medianNpr)}
            amount={medianNpr}
            caption="typical"
            align="middle"
            muted
            hideOnNarrow
          />
        )}

        <Tick
          position={at(highNpr)}
          amount={highNpr}
          caption="dearest"
          align="end"
          flagged={nearHigh}
        />

        {quoteStandsAlone && (
          <Quote position={at(quotedNpr)} amount={quotedNpr} above={quotedNpr - lowNpr} />
        )}
      </div>

      {nearHigh && (
        <p className="-mt-12 mb-4 max-w-[52ch] text-paper/85">
          You were quoted the dearest price anyone is asking —{" "}
          <span className="text-brass-bright">{npr(highNpr - lowNpr)} more</span> than the cheapest
          seller for the same thing.
        </p>
      )}

      {nearLow && (
        <p className="-mt-12 mb-4 max-w-[52ch] text-paper/85">
          You were quoted the best price we found. Nobody is selling it cheaper.
        </p>
      )}
    </div>
  );
}

function Tick({
  position,
  amount,
  caption,
  align = "start",
  muted = false,
  flagged = false,
  hideOnNarrow = false,
}: {
  position: number;
  amount: number;
  caption: string;
  align?: "start" | "middle" | "end";
  muted?: boolean;
  flagged?: boolean;
  hideOnNarrow?: boolean;
}) {
  const shift =
    align === "end" ? "translateX(-100%)" : align === "middle" ? "translateX(-50%)" : undefined;

  return (
    <div
      className={`absolute top-0 flex flex-col ${hideOnNarrow ? "hidden sm:flex" : ""}`}
      style={{ left: `${position}%`, transform: shift }}
    >
      <div
        className={`h-3 w-px ${flagged ? "bg-rust-soft" : muted ? "bg-rule-dark" : "bg-brass"} ${
          align === "end" ? "self-end" : align === "middle" ? "self-center" : ""
        }`}
      />
      <div
        className={`figures mt-2 text-sm whitespace-nowrap ${
          flagged ? "font-semibold text-rust-soft" : muted ? "text-paper/45" : "text-paper/80"
        } ${align === "end" ? "text-right" : align === "middle" ? "text-center" : ""}`}
      >
        {npr(amount)}
      </div>
      <div
        className={`text-xs whitespace-nowrap ${muted ? "text-paper/35" : "text-paper/55"} ${
          align === "end" ? "text-right" : align === "middle" ? "text-center" : ""
        }`}
      >
        {caption}
      </div>
    </div>
  );
}

/**
 * Where the user's own quotation lands, when it is not an end of the range.
 *
 * Drawn in rust because it is the one marker that is not an offer we found --
 * it is the number they were given, and the distance from the left end is
 * what they stand to save.
 */
function Quote({
  position,
  amount,
  above,
}: {
  position: number;
  amount: number;
  above: number;
}) {
  const align = position > 55 ? "end" : "start";

  return (
    <div
      className="absolute top-0"
      style={{ left: `${position}%`, transform: align === "end" ? "translateX(-100%)" : undefined }}
    >
      <div className={`h-7 w-px bg-rust-soft ${align === "end" ? "ml-auto" : ""}`} />
      <div className={`mt-1 whitespace-nowrap ${align === "end" ? "text-right" : ""}`}>
        <div className="figures text-sm font-semibold text-rust-soft">{npr(amount)}</div>
        <div className="text-xs text-paper/60">
          you were quoted
          {above > 0 && (
            <>
              {", "}
              <span className="text-brass-bright">{npr(above)} above the best</span>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
