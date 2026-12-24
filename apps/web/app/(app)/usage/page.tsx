import { GaugeIcon } from "lucide-react";
import Link from "next/link";
import { redirect } from "next/navigation";
import { SiteHeader } from "@/components/site-header";
import { UsageCards } from "@/components/usage-cards";
import { UsageFailures, UsageTable } from "@/components/usage-table";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { getUsage } from "@/lib/api/client";
import { sessionToken } from "@/lib/session";

export const metadata = { title: "Usage" };

const PERIODS = [7, 30, 90] as const;

/**
 * What the model calls behind this account's scans cost: totals, then each
 * step on each model, then what went wrong recently. Read from the
 * model_calls rows the API records for every request.
 */
export default async function UsagePage({
  searchParams,
}: {
  searchParams: Promise<{ days?: string }>;
}) {
  const token = await sessionToken();
  if (!token) redirect("/signin");

  const requested = Number((await searchParams).days);
  const days = PERIODS.find((period) => period === requested) ?? 30;
  const usage = await getUsage(token, days);

  const header = (
    <SiteHeader
      trail={[{ label: "Usage" }]}
      actions={
        <div className="flex gap-1" role="group" aria-label="Period">
          {PERIODS.map((period) => (
            <Button
              key={period}
              size="sm"
              variant={period === days ? "secondary" : "ghost"}
              aria-current={period === days ? "page" : undefined}
              asChild
            >
              <Link href={`/usage?days=${period}`}>{period} days</Link>
            </Button>
          ))}
        </div>
      }
    />
  );

  if (!usage.ok) {
    if (usage.error.kind === "unauthorized") redirect("/signin");
    return (
      <>
        {header}
        <div className="p-4 lg:p-6">
          <Alert variant="destructive">
            <AlertTitle>Usage could not be loaded</AlertTitle>
            <AlertDescription>{usage.error.message}</AlertDescription>
          </Alert>
        </div>
      </>
    );
  }

  if (usage.value.totals.calls === 0) {
    return (
      <>
        {header}
        <Empty className="m-4 border lg:m-6">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <GaugeIcon />
            </EmptyMedia>
            <EmptyTitle>No model calls in the last {days} days</EmptyTitle>
            <EmptyDescription>
              Each scan asks a model to identify the product and to explain the prices. Those
              requests, their cost and their speed show up here once you scan something.
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      </>
    );
  }

  return (
    <>
      {header}
      <div className="@container/main flex flex-1 flex-col gap-4 py-4 md:gap-6 md:py-6">
        <UsageCards usage={usage.value} />
        <section className="px-4 lg:px-6">
          <h2 className="mb-3 text-base font-medium">By step and model</h2>
          <UsageTable groups={usage.value.groups} />
        </section>
        {usage.value.recentFailures.length > 0 && (
          <section className="px-4 lg:px-6">
            <h2 className="mb-3 text-base font-medium">Recent failures</h2>
            <UsageFailures failures={usage.value.recentFailures} />
          </section>
        )}
      </div>
    </>
  );
}
