import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { PriceTable } from "@/components/price-table";
import { SpreadBar } from "@/components/spread-bar";
import { getScan } from "@/lib/api/client";
import type { Scan } from "@/lib/api/client";
import { ago, npr } from "@/lib/format";
import { sessionToken } from "@/lib/session";

export default async function ScanPage({ params }: { params: Promise<{ id: string }> }) {
  const token = await sessionToken();
  if (!token) redirect("/signin");

  const { id } = await params;
  const result = await getScan(token, id);

  if (!result.ok) {
    if (result.error.kind === "unauthorized") redirect("/signin");
    // Another user's scan and one that never existed answer identically,
    // which is what stops the id in the URL being worth probing.
    notFound();
  }

  const scan = result.value;

  return (
    <>
      <header className="mt-8">
        <h1 className="text-2xl font-extrabold">{scan.product}</h1>
        <p className="mt-1 text-sm text-ink-faint">
          {scan.summary.count > 0
            ? `Checked ${scan.summary.count} sellers ${ago(scan.observedAt)}`
            : ago(scan.observedAt)}
        </p>
        {scan.cachedReason && (
          <p className="mt-2 text-sm text-ink-soft">{scan.cachedReason}</p>
        )}
      </header>

      {scan.summary.count > 0 && (
        <section className="mt-6 rounded-sm bg-verdigris px-6 py-8 text-paper sm:px-10">
          <SpreadBar summary={scan.summary} quotedNpr={scan.quotedNpr} />
        </section>
      )}

      {scan.failureReason && (
        <p className="mt-8 border-l-2 border-rust pl-5 text-ink-soft">
          This scan stopped early: {scan.failureReason}
        </p>
      )}

      <Verdict scan={scan} />

      <section className="mt-14">
        <h2 className="border-b border-rule pb-3 text-lg font-semibold">New, from cheapest</h2>
        <div className="mt-1">
          <PriceTable rows={scan.rows} />
        </div>

        {scan.socialRows.length > 0 && (
          // Acknowledged rather than hidden: these are real sellers, and
          // "where can I get this" is half the question. They stay out of
          // the comparison because a post's price may be stale or "inbox".
          <p className="mt-3 text-sm text-ink-faint">
            {scan.socialRows.length === 1
              ? "1 post on Facebook, Instagram or TikTok mentions this."
              : `${scan.socialRows.length} posts on Facebook, Instagram or TikTok mention this.`}{" "}
            Social prices go stale and are often &ldquo;inbox&rdquo;, so they are not compared.
          </p>
        )}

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
        Written by {verdict.modelUsed ?? "a free model"} from the table above, which was
        measured rather than written. Median{" "}
        {summary.medianNpr !== null ? npr(summary.medianNpr) : "—"} across {summary.count}{" "}
        listings.
      </p>
    </section>
  );
}
