"use client";

import { Bar, BarChart, CartesianGrid, Cell, LabelList, ReferenceLine, XAxis, YAxis } from "recharts";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { type ChartConfig, ChartContainer, ChartTooltip } from "@/components/ui/chart";
import type { PricedRow, PriceSummary } from "@/lib/api/client";
import { npr, percent } from "@/lib/format";

/**
 * Every seller's price for one product, as bars, with the user's quotation
 * and the typical price drawn across them.
 *
 * Built on shadcn's chart component, which replaces the template's
 * visitors-over-time area chart -- time series is not what a scan produces.
 * What it produces is a spread, and a spread is read fastest as bars of
 * different lengths against a line marking what you were quoted.
 */

const config = {
  price: { label: "Price", color: "var(--chart-2)" },
} satisfies ChartConfig;

export function PriceChart({
  rows,
  summary,
  quotedNpr,
}: {
  rows: PricedRow[];
  summary: PriceSummary;
  quotedNpr: number | null;
}) {
  const data = rows
    .filter((row) => !row.isOutlier)
    .map((row) => ({
      seller: row.store || "Unknown seller",
      price: row.landedNpr,
      best: row.deltaVsBestNpr === 0,
      title: row.title,
    }));

  if (data.length === 0) return null;

  const above = quotedNpr !== null && summary.lowNpr !== null ? quotedNpr - summary.lowNpr : null;

  return (
    <Card className="@container/card">
      <CardHeader>
        <CardTitle>Price by seller</CardTitle>
        <CardDescription>
          {data.length} sellers, cheapest first. The dashed line is the typical price.
        </CardDescription>
        {summary.spreadPct !== null && (
          <CardAction>
            <Badge variant="outline" className="figures">
              {percent(summary.spreadPct)} spread
            </Badge>
          </CardAction>
        )}
      </CardHeader>

      <CardContent className="px-2 sm:px-6">
        <ChartContainer config={config} className="aspect-auto w-full" style={{ height: 44 * data.length + 56 }}>
          <BarChart data={data} layout="vertical" margin={{ left: 8, right: 72, top: 24 }}>
            <CartesianGrid horizontal={false} />
            <YAxis
              dataKey="seller"
              type="category"
              tickLine={false}
              axisLine={false}
              width={112}
              tick={{ fontSize: 12 }}
              tickFormatter={(value: string) => (value.length > 16 ? `${value.slice(0, 15)}…` : value)}
            />
            <XAxis type="number" hide domain={[0, (max: number) => Math.max(max, quotedNpr ?? 0) * 1.05]} />
            <ChartTooltip
              cursor={{ fill: "var(--muted)" }}
              content={({ active, payload }) => {
                const point = payload?.[0]?.payload as (typeof data)[number] | undefined;
                if (!active || !point) return null;
                return (
                  <div className="max-w-72 rounded-lg border bg-background px-3 py-2 text-xs shadow-xl">
                    <div className="font-medium">{point.seller}</div>
                    <div className="mt-0.5 line-clamp-2 text-muted-foreground">{point.title}</div>
                    <div className="figures mt-1.5 font-medium">{npr(point.price)}</div>
                  </div>
                );
              }}
            />
            {summary.medianNpr !== null && (
              <ReferenceLine
                x={summary.medianNpr}
                stroke="var(--muted-foreground)"
                strokeDasharray="4 4"
              />
            )}
            {quotedNpr !== null && (
              <ReferenceLine
                x={quotedNpr}
                stroke="var(--destructive)"
                strokeWidth={2}
                label={{
                  value: `quoted ${npr(quotedNpr)}`,
                  position: "top",
                  fontSize: 11,
                  fill: "var(--destructive)",
                }}
              />
            )}
            <Bar dataKey="price" radius={4} barSize={22}>
              {data.map((point) => (
                <Cell
                  key={point.seller + point.price}
                  fill={point.best ? "var(--color-price)" : "var(--muted-foreground)"}
                  fillOpacity={point.best ? 1 : 0.35}
                />
              ))}
              <LabelList
                dataKey="price"
                position="right"
                className="figures fill-foreground"
                fontSize={12}
                formatter={(value) => npr(Number(value))}
              />
            </Bar>
          </BarChart>
        </ChartContainer>
      </CardContent>

      {above !== null && (
        <CardFooter className="text-sm">
          {above > 0 ? (
            <p>
              You were quoted <span className="figures font-medium text-destructive">{npr(above)}</span>{" "}
              more than the cheapest seller.
            </p>
          ) : (
            <p>You were quoted the best price on offer.</p>
          )}
        </CardFooter>
      )}
    </Card>
  );
}
