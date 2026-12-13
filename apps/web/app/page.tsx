import Link from "next/link";
import { SpreadBar } from "@/components/spread-bar";
import { ago, npr, percent } from "@/lib/format";
import { allowance, savingsIdentified, scans } from "@/lib/mock";
import type { Scan } from "@/lib/types";

/**
 * The dashboard.
 *
 * Opens on the spread from the most recent scan rather than on a row of
 * counters. The counters a generic dashboard would lead with -- scans run,
 * sellers checked, rupees saved -- describe how much the tool has been used.
 * The spread describes what it found, which is the only reason anyone opened
 * it.
 */
export default function Dashboard() {
  const [latest, ...earlier] = scans;

  return (
    <>
      <LatestFinding scan={latest} />

      <section className="mt-16">
        <div className="flex items-baseline justify-between gap-4 border-b border-rule pb-3">
          <h2 className="text-lg font-semibold">Earlier scans</h2>
          <p className="text-sm text-ink-faint">
            <span className="figures">{npr(savingsIdentified())}</span> between best and worst,
            across {scans.length} scans
          </p>
        </div>

        <ol>
          {earlier.map((scan) => (
            <ScanRow key={scan.id} scan={scan} />
          ))}
        </ol>

        {earlier.length === 0 && (
          <p className="py-8 text-ink-soft">
            Nothing else yet. <Link href="/scan/new" className="text-brass underline">Scan something</Link>{" "}
            and it will show up here.
          </p>
        )}
      </section>

      <Allowance />
    </>
  );
}

function LatestFinding({ scan }: { scan: Scan }) {
  return (
    <section className="mt-8">
      <div className="rounded-sm bg-verdigris px-6 py-8 text-paper sm:px-10 sm:py-10">
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
          <h1 className="text-xl font-semibold">{scan.product}</h1>
          <p className="text-sm text-paper/55">
            {scan.storesSearched} sellers, {ago(scan.observedAt)}
          </p>
        </div>

        <div className="mt-8">
          <SpreadBar summary={scan.summary} quotedNpr={scan.quotedNpr} />
        </div>

        {scan.verdict.isGrounded && (
          <p className="max-w-[64ch] border-t border-rule-dark pt-6 text-paper/85">
            {scan.verdict.recommendation}
          </p>
        )}

        <Link
          href={`/scan/${scan.id}`}
          className="mt-6 inline-block border-b border-brass pb-0.5 text-sm text-brass-bright"
        >
          See all {scan.rows.length} listings
        </Link>
      </div>
    </section>
  );
}

function ScanRow({ scan }: { scan: Scan }) {
  const { lowNpr, highNpr, spreadPct } = scan.summary;

  return (
    <li className="border-b border-rule">
      <Link href={`/scan/${scan.id}`} className="group flex flex-wrap items-baseline gap-x-6 gap-y-1 py-4">
        <span className="flex-1 basis-56 font-semibold group-hover:text-verdigris">
          {scan.product}
        </span>

        <span className="figures text-sm text-ink-soft">
          {lowNpr !== null && highNpr !== null ? `${npr(lowNpr)} – ${npr(highNpr)}` : "no prices"}
        </span>

        <span className="w-24 text-right text-sm text-ink-soft">
          {spreadPct !== null ? `${percent(spreadPct)} apart` : "—"}
        </span>

        <span className="w-28 text-right text-sm text-ink-faint">{ago(scan.observedAt)}</span>
      </Link>

      {scan.cachedReason && (
        <p className="-mt-2 pb-3 text-xs text-ink-faint">{scan.cachedReason}</p>
      )}
    </li>
  );
}

function Allowance() {
  const left = allowance.limit - allowance.spent;

  return (
    <section className="mt-14 border-t border-rule pt-5">
      <p className="text-sm text-ink-soft">
        <span className="figures">{left}</span> of {allowance.limit} model requests left today.
        Repeat scans of the same photo are answered from the last one and cost nothing.
      </p>
    </section>
  );
}
