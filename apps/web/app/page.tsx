import Link from "next/link";
import { redirect } from "next/navigation";
import { SpreadBar } from "@/components/spread-bar";
import { getAllowance, getScan, listScans } from "@/lib/api/client";
import type { Allowance, Scan, ScanSummary } from "@/lib/api/client";
import { ago, npr, percent } from "@/lib/format";
import { sessionToken } from "@/lib/session";

/**
 * The dashboard.
 *
 * Opens on the spread from the most recent scan rather than on a row of
 * counters. The counters a generic dashboard would lead with — scans run,
 * sellers checked, rupees saved — describe how much the tool has been used.
 * The spread describes what it found, which is the only reason anyone opened
 * it.
 */
export default async function Dashboard() {
  const token = await sessionToken();
  if (!token) redirect("/signin");

  const [scansResult, allowanceResult] = await Promise.all([
    listScans(token),
    getAllowance(token),
  ]);

  if (!scansResult.ok) {
    if (scansResult.error.kind === "unauthorized") redirect("/signin");
    return <Unreachable message={scansResult.error.message} />;
  }

  const scans = scansResult.value;
  const allowance = allowanceResult.ok ? allowanceResult.value : null;

  if (scans.length === 0) {
    return <NothingYet allowance={allowance} />;
  }

  const [latest, ...earlier] = scans;
  const detail = await getScan(token, latest.id);

  return (
    <>
      {detail.ok ? <LatestFinding scan={detail.value} /> : <Summary scan={latest} />}

      <section className="mt-16">
        <div className="flex items-baseline justify-between gap-4 border-b border-rule pb-3">
          <h2 className="text-lg font-semibold">Earlier scans</h2>
          {spreadAcross(scans) > 0 && (
            <p className="text-sm text-ink-faint">
              <span className="figures">{npr(spreadAcross(scans))}</span> between best and worst,
              across {scans.length} scans
            </p>
          )}
        </div>

        {earlier.length > 0 ? (
          <ol>
            {earlier.map((scan) => (
              <ScanRow key={scan.id} scan={scan} />
            ))}
          </ol>
        ) : (
          <p className="py-6 text-ink-soft">
            Just the one so far.{" "}
            <Link href="/scan/new" className="text-brass underline underline-offset-4">
              Scan something else
            </Link>{" "}
            to compare.
          </p>
        )}
      </section>

      <AllowanceNote allowance={allowance} />
    </>
  );
}

function LatestFinding({ scan }: { scan: Scan }) {
  const found = scan.rows.length > 0;

  return (
    <section className="mt-8">
      <div className="rounded-sm bg-verdigris px-6 py-8 text-paper sm:px-10 sm:py-10">
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
          <h1 className="text-xl font-semibold">{scan.product}</h1>
          <p className="text-sm text-paper/55">{ago(scan.observedAt)}</p>
        </div>

        {found ? (
          <>
            <div className="mt-8">
              <SpreadBar summary={scan.summary} quotedNpr={scan.quotedNpr} />
            </div>

            {scan.verdict.isGrounded && (
              <p className="max-w-[64ch] border-t border-rule-dark pt-6 text-paper/85">
                {scan.verdict.recommendation}
              </p>
            )}
          </>
        ) : (
          // A scan that found nothing is not a finding, and an empty spread
          // band above a failure message reads as a comparison that happens
          // to be blank rather than as a scan that did not finish.
          <p className="mt-6 max-w-[56ch] text-paper/85">
            {scan.failureReason ?? "This scan found no listings to compare."}
          </p>
        )}

        <Link
          href={`/scan/${scan.id}`}
          className="mt-6 inline-block border-b border-brass pb-0.5 text-sm text-brass-bright"
        >
          {found ? `See all ${scan.rows.length} listings` : "See what happened"}
        </Link>
      </div>
    </section>
  );
}

/** Shown when the detail call failed but the list did. */
function Summary({ scan }: { scan: ScanSummary }) {
  return (
    <section className="mt-8 rounded-sm bg-verdigris px-6 py-8 text-paper sm:px-10">
      <h1 className="text-xl font-semibold">{scan.product}</h1>
      <div className="mt-8">
        <SpreadBar summary={scan.summary} quotedNpr={null} />
      </div>
    </section>
  );
}

function ScanRow({ scan }: { scan: ScanSummary }) {
  const { lowNpr, highNpr, spreadPct } = scan.summary;

  return (
    <li className="border-b border-rule">
      <Link
        href={`/scan/${scan.id}`}
        className="group flex flex-wrap items-baseline gap-x-6 gap-y-1 py-4"
      >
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

/**
 * An empty screen is an invitation, not a report that there is nothing here.
 */
function NothingYet({ allowance }: { allowance: Allowance | null }) {
  return (
    <>
      <section className="mt-16 max-w-[52ch]">
        <h1 className="text-2xl font-extrabold">Nothing scanned yet</h1>
        <p className="mt-3 text-ink-soft">
          Photograph a product and Bhau works out what it is, finds it on Nepali sites, and
          tells you what it should cost — and why the cheapest listing is usually cheapest for
          a reason.
        </p>

        <Link
          href="/scan/new"
          className="mt-8 inline-block bg-verdigris px-5 py-2.5 text-paper"
        >
          Scan something
        </Link>
      </section>

      <AllowanceNote allowance={allowance} />
    </>
  );
}

function Unreachable({ message }: { message: string }) {
  return (
    <section className="mt-16 max-w-[52ch]">
      <h1 className="text-xl font-semibold">Bhau is not answering</h1>
      <p className="mt-3 text-ink-soft">{message}</p>
      <p className="mt-3 text-sm text-ink-faint">
        If you are running this locally, start the API with{" "}
        <code className="bg-paper-sunk px-1">npm run api:dev</code>.
      </p>
    </section>
  );
}

function AllowanceNote({ allowance }: { allowance: Allowance | null }) {
  if (!allowance) return null;

  return (
    <section className="mt-14 border-t border-rule pt-5">
      <p className="text-sm text-ink-soft">
        <span className="figures">{allowance.remaining}</span> of {allowance.limit} model
        requests left today. Scanning the same photo twice is answered from the first and costs
        nothing.
      </p>
    </section>
  );
}

/** How much lies between the cheapest and dearest offer, summed over scans. */
function spreadAcross(scans: ScanSummary[]): number {
  return scans.reduce((total, scan) => {
    const { lowNpr, highNpr } = scan.summary;
    return total + (lowNpr !== null && highNpr !== null ? highNpr - lowNpr : 0);
  }, 0);
}
