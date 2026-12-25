import type { Usage } from "@/lib/api/client";
import { compact, usd } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * The four totals for the period: how many model calls, how many tokens, what
 * they cost, and how many failed.
 */
export function UsageCards({ usage }: { usage: Usage }) {
  const { calls, failures, inputTokens, outputTokens, costUsd, unpricedCalls } = usage.totals;
  const failureRate = calls > 0 ? Math.round((failures / calls) * 100) : 0;

  const totals = [
    {
      label: "Estimated cost",
      value: usd(costUsd),
      note:
        unpricedCalls > 0
          ? `${unpricedCalls} ${unpricedCalls === 1 ? "call" : "calls"} on models with no known price not included`
          : "From list prices; your invoice is final",
    },
    { label: "Model calls", value: String(calls), note: `In the last ${usage.days} days` },
    {
      label: "Tokens",
      value: compact(inputTokens + outputTokens),
      note: `${compact(inputTokens)} in, ${compact(outputTokens)} out`,
    },
    {
      label: "Failed calls",
      value: String(failures),
      note: failures > 0 ? `${failureRate}% of calls` : "Every call was answered",
      bad: failures > 0,
    },
  ];

  return (
    <dl className="grid gap-px overflow-hidden rounded-xl border bg-border sm:grid-cols-2 xl:grid-cols-4">
      {totals.map((total) => (
        <div key={total.label} className="bg-background p-5">
          <dt className="text-sm text-muted-foreground">{total.label}</dt>
          <dd className={cn("mt-1 text-3xl font-semibold tracking-tight", total.bad && "text-destructive")}>
            {total.value}
          </dd>
          <dd className="mt-1 text-sm text-muted-foreground">{total.note}</dd>
        </div>
      ))}
    </dl>
  );
}
