import { ExternalLinkIcon } from "lucide-react";
import { DriverBadge, MatchLabel } from "@/components/badges";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { PricedRow } from "@/lib/api/client";
import { npr } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * Listings as a shadcn table: one set of columns, so prices read straight
 * down. Every row carries what made its price, because the cheapest listing
 * is usually cheapest for a reason the buyer would have paid to avoid.
 */
export function PriceTable({
  rows,
  rank = "headline",
}: {
  rows: PricedRow[];
  /** Only the headline table may name a best price; the others are other products. */
  rank?: "headline" | "aside";
}) {
  if (rows.length === 0) return null;

  // When no seller states delivery, say it once rather than on every row.
  const noneStateDelivery = rows.every((row) => !row.shippingKnown);

  return (
    <div className="overflow-hidden rounded-lg border">
      <Table className="table-fixed">
        <TableHeader className="bg-muted/50">
          <TableRow>
            <TableHead className="pl-4">Seller</TableHead>
            <TableHead className="w-28 text-right sm:w-32">Price</TableHead>
            <TableHead className="hidden w-32 text-right sm:table-cell">Difference</TableHead>
            <TableHead className="hidden w-28 pr-4 text-right sm:table-cell">Match</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => {
            const cheapest = row.deltaVsBestNpr === 0 && !row.isOutlier;
            const best = cheapest && rank === "headline";

            return (
              <TableRow key={row.id} className={cn(row.isOutlier && "opacity-50")}>
                <TableCell className="py-3 pl-4 whitespace-normal">
                  <div className="flex items-center gap-2">
                    <span className="truncate font-medium">{row.store || "Unknown seller"}</span>
                    {best && <Badge>Best price</Badge>}
                  </div>
                  <a
                    href={row.url}
                    target="_blank"
                    rel="noreferrer"
                    className="group mt-0.5 flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
                  >
                    <span className="truncate">{row.title}</span>
                    <ExternalLinkIcon className="size-3 shrink-0 opacity-0 group-hover:opacity-100" />
                  </a>
                  {(row.drivers.length > 0 || row.isOutlier || (!row.shippingKnown && !noneStateDelivery)) && (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {row.isOutlier && (
                        <Badge variant="destructive">Price looks wrong, not compared</Badge>
                      )}
                      {row.drivers.map((evidence) => (
                        <DriverBadge key={evidence.driver} evidence={evidence} />
                      ))}
                      {!row.shippingKnown && !noneStateDelivery && (
                        <span className="text-xs text-muted-foreground">Delivery not stated</span>
                      )}
                    </div>
                  )}
                </TableCell>
                <TableCell className="figures text-right align-top font-medium">
                  {npr(row.landedNpr)}
                  <div className="text-xs font-normal text-muted-foreground sm:hidden">
                    {cheapest ? (best ? "best" : "cheapest") : `+${npr(row.deltaVsBestNpr)}`}
                  </div>
                </TableCell>
                <TableCell className="figures hidden text-right align-top text-muted-foreground sm:table-cell">
                  {row.isOutlier ? "—" : cheapest ? (best ? "best" : "cheapest") : `+${npr(row.deltaVsBestNpr)}`}
                </TableCell>
                <TableCell className="hidden pr-4 text-right align-top sm:table-cell">
                  <MatchLabel row={row} />
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
        {noneStateDelivery && (
          <TableCaption className="mt-0 border-t bg-muted/50 py-2.5 text-left text-xs">
            <span className="pl-4">No seller states a delivery charge, so every total may be a little low.</span>
          </TableCaption>
        )}
      </Table>
    </div>
  );
}
