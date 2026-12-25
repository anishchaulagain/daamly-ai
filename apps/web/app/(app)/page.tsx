import { redirect } from "next/navigation";
import { OverviewPanel } from "@/components/overview-panel";
import { QuickScan } from "@/components/quick-scan";
import { ScansTable } from "@/components/scans-table";
import { SiteHeader } from "@/components/site-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { getScan, listScans } from "@/lib/api/client";
import { sessionToken } from "@/lib/session";

export const metadata = { title: "Overview" };

/** How many scans the panel's menu offers; the table below has the rest. */
const CHOICES = 10;

/**
 * Overview: the answer to the latest scan, a place to start the next one, and
 * every scan so far. `?scan=` puts a different scan in the panel.
 */
export default async function Overview({
  searchParams,
}: {
  searchParams: Promise<{ scan?: string | string[] }>;
}) {
  const token = await sessionToken();
  if (!token) redirect("/signin");

  const [scans, { scan: requested }] = await Promise.all([listScans(token), searchParams]);
  const header = <SiteHeader trail={[{ label: "Overview" }]} />;

  if (!scans.ok) {
    if (scans.error.kind === "unauthorized") redirect("/signin");
    return (
      <>
        {header}
        <div className="p-4 lg:p-8">
          <Alert variant="destructive">
            <AlertTitle>Daamly isn&rsquo;t answering</AlertTitle>
            <AlertDescription>{scans.error.message}</AlertDescription>
          </Alert>
        </div>
      </>
    );
  }

  if (scans.value.length === 0) return <FirstScan header={header} />;

  // The newest scan that actually found prices leads the page; a failed
  // scan at the top would push the useful one out of view.
  const priced = scans.value.filter((scan) => scan.summary.count > 0);
  const shown = priced.find((scan) => scan.id === requested) ?? priced[0];
  const scan = shown ? await getScan(token, shown.id) : null;

  // A scan opened from further back still needs its place in the menu.
  const choices = priced.slice(0, CHOICES);
  if (shown && !choices.includes(shown)) choices.push(shown);

  return (
    <>
      {header}
      <div className="flex w-full max-w-7xl flex-1 flex-col gap-8 p-4 lg:p-8">
        <h1 className="sr-only">Overview</h1>
        <div className={scan?.ok ? "grid gap-6 xl:grid-cols-[minmax(0,1fr)_20rem]" : "grid"}>
          {scan?.ok && <OverviewPanel scan={scan.value} choices={choices} />}
          <QuickScan />
        </div>
        <section>
          <h2 className="mb-3 text-xl font-semibold tracking-tight">Your scans</h2>
          <ScansTable data={scans.value} />
        </section>
      </div>
    </>
  );
}

/** Before the first scan the page has one job, so it shows one thing to do. */
function FirstScan({ header }: { header: React.ReactNode }) {
  return (
    <>
      {header}
      <div className="flex w-full max-w-3xl flex-1 flex-col gap-6 p-4 lg:p-8">
        <div>
          <h1 className="text-3xl font-semibold tracking-tight text-balance">
            Know what it should cost before you pay
          </h1>
          <p className="mt-2 max-w-[60ch] text-muted-foreground">
            Show Daamly a product. It works out what it is, finds it on Nepali sites, and tells you the
            usual price and who sells it for less.
          </p>
        </div>
        <QuickScan className="min-h-72" />
      </div>
    </>
  );
}
