import Link from "next/link";
import { notFound } from "next/navigation";
import { PriceTable } from "@/components/price-table";
import { SpreadBar } from "@/components/spread-bar";
import { ago, npr } from "@/lib/format";
import { findScan, scans } from "@/lib/mock";
import type { Scan } from "@/lib/types";

export function generateStaticParams() {
  return scans.map((scan) => ({ id: scan.id }));
}

export default async function ScanPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const scan = findScan(id);

  if (!scan) notFound();

  return (
    <>
      <header className="mt-8">
        <h1 className="text-2xl font-extrabold">{scan.product}</h1>
        <p className="mt-1 text-sm text-ink-faint">
          {`Checked ${scan.storesSearched} sellers ${ago(scan.observedAt)}`}
          {scan.storesFailed > 0 && `, ${scan.storesFailed} did not respond`}
        </p>
        {scan.cachedReason && (
          <p className="mt-2 text-sm text-ink-soft">{scan.cachedReason}</p>
        )}
      </header>

      <section className="mt-6 rounded-sm bg-verdigris px-6 py-8 text-paper sm:px-10">
        <SpreadBar summary={scan.summary} quotedNpr={scan.quotedNpr} />
      </section>

      <Verdict scan={scan} />

      <section className="mt-14">
        <h2 className="border-b border-rule pb-3 text-lg font-semibold">
          New, from cheapest
        </h2>
        <div className="mt-1">
          <PriceTable rows={scan.rows} />
        </div>

        {scan.undisclosedCount > 0 && (
          <p className="mt-3 text-sm text-ink-faint">
            {scan.undisclosedCount} more sellers listed this without a price. They are not
            in the comparison.
          </p>
        )}
      </section>

      {scan.usedRows.length > 0 && (
        <section className="mt-14">
          <h2 className="border-b border-rule pb-3 text-lg font-semibold">Used and refurbished</h2>
          <div className="mt-1">
            <PriceTable
              rows={scan.usedRows}
              rank="aside"
              caption="Priced separately. A used unit is the same product at a different price, not a cheaper way to buy a new one."
            />
          </div>
        </section>
      )}

      {scan.variantRows.length > 0 && (
        <section className="mt-14">
          <h2 className="border-b border-rule pb-3 text-lg font-semibold">
            Other configurations
          </h2>
          <div className="mt-1">
            <PriceTable
              rows={scan.variantRows}
              rank="aside"
              caption="Close, but not what you scanned. Worth seeing, and they cannot set the price above."
            />
          </div>
        </section>
      )}

      <nav className="mt-16 border-t border-rule pt-5">
        <Link href="/" className="text-sm text-ink-soft hover:text-ink">
          Back to all scans
        </Link>
      </nav>
    </>
  );
}

function Verdict({ scan }: { scan: Scan }) {
  const { verdict, summary } = scan;

  if (!verdict.isGrounded) {
    return (
      <section className="mt-10 border-l-2 border-rule pl-5">
        <p className="max-w-[64ch] text-ink-soft">
          No written explanation this time — every free model was busy. The prices above are
          unaffected; they are measured, not written.
        </p>
      </section>
    );
  }

  return (
    <section className="mt-10 border-l-2 border-brass pl-5">
      <p className="max-w-[64ch] text-lg">{verdict.recommendation}</p>

      <p className="mt-3 max-w-[64ch] text-ink-soft">{verdict.spreadExplanation}</p>

      {verdict.caveats.length > 0 && (
        <ul className="mt-4 max-w-[64ch] space-y-1.5">
          {verdict.caveats.map((caveat) => (
            <li key={caveat} className="text-sm text-ink-soft">
              {caveat}
            </li>
          ))}
        </ul>
      )}

      <p className="mt-4 text-xs text-ink-faint">
        Written by {verdict.modelUsed} from the table above, which was measured rather than
        written. Median {summary.medianNpr !== null ? npr(summary.medianNpr) : "—"} across{" "}
        {summary.count} listings.
      </p>
    </section>
  );
}
