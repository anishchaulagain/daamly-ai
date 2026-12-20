import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardAction,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import type { Allowance, Scan } from "@/lib/api/client";
import { npr, percent } from "@/lib/format";

/**
 * The four numbers worth seeing first, in the KPI cards from shadcn's
 * dashboard-01 block. The template shows revenue and visitors; a scan's
 * equivalents are what the best price is, how far the market spreads, how
 * far the user's quotation sits from the best, and how many scans are left
 * today.
 */
export function OverviewCards({ scan, allowance }: { scan: Scan; allowance: Allowance | null }) {
  const best = scan.rows.find((row) => row.deltaVsBestNpr === 0 && !row.isOutlier);
  const { lowNpr, highNpr, spreadPct, count } = scan.summary;
  const above = scan.quotedNpr !== null && lowNpr !== null ? scan.quotedNpr - lowNpr : null;

  return (
    <div className="grid grid-cols-1 gap-4 px-4 *:data-[slot=card]:bg-gradient-to-t *:data-[slot=card]:from-primary/5 *:data-[slot=card]:to-card *:data-[slot=card]:shadow-xs lg:px-6 @xl/main:grid-cols-2 @5xl/main:grid-cols-4 dark:*:data-[slot=card]:bg-card">
      <Card className="@container/card">
        <CardHeader>
          <CardDescription>Best price</CardDescription>
          <CardTitle className="figures text-2xl font-semibold @[250px]/card:text-3xl">
            {lowNpr !== null ? npr(lowNpr) : "—"}
          </CardTitle>
        </CardHeader>
        <CardFooter className="flex-col items-start gap-1 text-sm">
          <div className="line-clamp-1 font-medium">{scan.product}</div>
          <div className="line-clamp-1 text-muted-foreground">
            {best ? `at ${best.store}` : "No seller stated a price"}
          </div>
        </CardFooter>
      </Card>

      <Card className="@container/card">
        <CardHeader>
          <CardDescription>Spread</CardDescription>
          <CardTitle className="figures text-2xl font-semibold @[250px]/card:text-3xl">
            {spreadPct !== null ? percent(spreadPct) : "—"}
          </CardTitle>
          {spreadPct !== null && spreadPct > 40 && (
            <CardAction>
              <Badge variant="outline" className="text-warning">
                Wide
              </Badge>
            </CardAction>
          )}
        </CardHeader>
        <CardFooter className="flex-col items-start gap-1 text-sm">
          <div className="font-medium">
            {lowNpr !== null && highNpr !== null ? `${npr(lowNpr)} – ${npr(highNpr)}` : "Nothing to compare"}
          </div>
          <div className="text-muted-foreground">across {count} sellers</div>
        </CardFooter>
      </Card>

      <Card className="@container/card">
        <CardHeader>
          <CardDescription>{above !== null ? "Above the best price" : "Sellers compared"}</CardDescription>
          <CardTitle
            className={`figures text-2xl font-semibold @[250px]/card:text-3xl ${
              above !== null && above > 0 ? "text-destructive" : ""
            }`}
          >
            {above !== null ? (above > 0 ? `+${npr(above)}` : "Best price") : count}
          </CardTitle>
        </CardHeader>
        <CardFooter className="flex-col items-start gap-1 text-sm">
          <div className="font-medium">
            {above !== null ? `You were quoted ${npr(scan.quotedNpr ?? 0)}` : "Matched to this product"}
          </div>
          <div className="text-muted-foreground">
            {above !== null ? "from the uploaded quotation" : "after removing accessories and variants"}
          </div>
        </CardFooter>
      </Card>

      <Card className="@container/card">
        <CardHeader>
          <CardDescription>Requests left today</CardDescription>
          <CardTitle className="figures text-2xl font-semibold @[250px]/card:text-3xl">
            {allowance ? `${allowance.remaining} / ${allowance.limit}` : "—"}
          </CardTitle>
        </CardHeader>
        <CardFooter className="flex-col items-start gap-1 text-sm">
          <div className="font-medium">
            {allowance ? `About ${Math.floor(allowance.remaining / 2)} more scans` : "Allowance unavailable"}
          </div>
          <div className="text-muted-foreground">Resets at midnight UTC</div>
        </CardFooter>
      </Card>
    </div>
  );
}
