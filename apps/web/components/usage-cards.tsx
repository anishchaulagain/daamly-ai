import { Card, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import type { Usage } from "@/lib/api/client";
import { compact, usd } from "@/lib/format";

/**
 * The four totals for the period, in the same KPI cards as the overview:
 * how many model calls, how many tokens, what they cost, and how many failed.
 */
export function UsageCards({ usage }: { usage: Usage }) {
  const { calls, failures, inputTokens, outputTokens, costUsd, unpricedCalls } = usage.totals;
  const failureRate = calls > 0 ? Math.round((failures / calls) * 100) : 0;

  return (
    <div className="grid grid-cols-1 gap-4 px-4 *:data-[slot=card]:bg-gradient-to-t *:data-[slot=card]:from-primary/5 *:data-[slot=card]:to-card *:data-[slot=card]:shadow-xs lg:px-6 @xl/main:grid-cols-2 @5xl/main:grid-cols-4 dark:*:data-[slot=card]:bg-card">
      <Card className="@container/card">
        <CardHeader>
          <CardDescription>Model calls</CardDescription>
          <CardTitle className="figures text-2xl font-semibold @[250px]/card:text-3xl">
            {calls}
          </CardTitle>
        </CardHeader>
        <CardFooter className="text-sm text-muted-foreground">
          in the last {usage.days} days
        </CardFooter>
      </Card>

      <Card className="@container/card">
        <CardHeader>
          <CardDescription>Tokens</CardDescription>
          <CardTitle className="figures text-2xl font-semibold @[250px]/card:text-3xl">
            {compact(inputTokens + outputTokens)}
          </CardTitle>
        </CardHeader>
        <CardFooter className="text-sm text-muted-foreground">
          {compact(inputTokens)} in · {compact(outputTokens)} out
        </CardFooter>
      </Card>

      <Card className="@container/card">
        <CardHeader>
          <CardDescription>Estimated cost</CardDescription>
          <CardTitle className="figures text-2xl font-semibold @[250px]/card:text-3xl">
            {usd(costUsd)}
          </CardTitle>
        </CardHeader>
        <CardFooter className="text-sm text-muted-foreground">
          {unpricedCalls > 0
            ? `${unpricedCalls} ${unpricedCalls === 1 ? "call" : "calls"} on models with no known price not included`
            : "from list prices; your invoice is final"}
        </CardFooter>
      </Card>

      <Card className="@container/card">
        <CardHeader>
          <CardDescription>Failed calls</CardDescription>
          <CardTitle
            className={`figures text-2xl font-semibold @[250px]/card:text-3xl ${
              failures > 0 ? "text-destructive" : ""
            }`}
          >
            {failures}
          </CardTitle>
        </CardHeader>
        <CardFooter className="text-sm text-muted-foreground">
          {failures > 0 ? `${failureRate}% of calls` : "every call answered"}
        </CardFooter>
      </Card>
    </div>
  );
}
