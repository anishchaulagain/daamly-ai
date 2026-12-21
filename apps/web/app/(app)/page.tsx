import { PlusIcon, ScanSearchIcon } from "lucide-react";
import Link from "next/link";
import { redirect } from "next/navigation";
import { OverviewCards } from "@/components/overview-cards";
import { PriceChart } from "@/components/price-chart";
import { ScansTable } from "@/components/scans-table";
import { SiteHeader } from "@/components/site-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { getAllowance, getScan, listScans } from "@/lib/api/client";
import { sessionToken } from "@/lib/session";

export const metadata = { title: "Overview" };

/**
 * Overview, laid out as shadcn's dashboard-01: KPI cards, a chart, a data
 * table. Each is fed by the latest scan or the scan history.
 */
export default async function Overview() {
  const token = await sessionToken();
  if (!token) redirect("/signin");

  const [scans, allowance] = await Promise.all([listScans(token), getAllowance(token)]);

  const header = (
    <SiteHeader
      trail={[{ label: "Overview" }]}
      actions={
        <Button size="sm" asChild className="hidden sm:inline-flex">
          <Link href="/scan/new">
            <PlusIcon />
            New scan
          </Link>
        </Button>
      }
    />
  );

  if (!scans.ok) {
    if (scans.error.kind === "unauthorized") redirect("/signin");
    return (
      <>
        {header}
        <div className="p-4 lg:p-6">
          <Alert variant="destructive">
            <AlertTitle>Daamly isn&rsquo;t answering</AlertTitle>
            <AlertDescription>{scans.error.message}</AlertDescription>
          </Alert>
        </div>
      </>
    );
  }

  if (scans.value.length === 0) {
    return (
      <>
        {header}
        <Empty className="m-4 border lg:m-6">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <ScanSearchIcon />
            </EmptyMedia>
            <EmptyTitle>No scans yet</EmptyTitle>
            <EmptyDescription>
              Upload a photo, a screenshot of a listing, or a shop&rsquo;s PDF quotation. Daamly works out
              what it is, finds it on Nepali sites, and shows what it should cost.
            </EmptyDescription>
          </EmptyHeader>
          <EmptyContent>
            <Button asChild>
              <Link href="/scan/new">Scan a product</Link>
            </Button>
          </EmptyContent>
        </Empty>
      </>
    );
  }

  // The newest scan that actually found prices leads the page; a failed
  // scan at the top would push the useful one out of view.
  const latestWithPrices = scans.value.find((scan) => scan.summary.count > 0) ?? scans.value[0];
  const latest = await getScan(token, latestWithPrices.id);

  return (
    <>
      {header}
      <div className="@container/main flex flex-1 flex-col gap-4 py-4 md:gap-6 md:py-6">
        {latest.ok && (
          <>
            <OverviewCards scan={latest.value} allowance={allowance.ok ? allowance.value : null} />
            <div className="px-4 lg:px-6">
              <PriceChart
                rows={latest.value.rows}
                summary={latest.value.summary}
                quotedNpr={latest.value.quotedNpr}
              />
            </div>
          </>
        )}
        <section className="px-4 lg:px-6">
          <h2 className="mb-3 text-base font-medium">All scans</h2>
          <ScansTable data={scans.value} />
        </section>
      </div>
    </>
  );
}
