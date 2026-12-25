"use client";

import { useState } from "react";
import { DRIVER_LABELS } from "@/components/badges";
import { PricePanel } from "@/components/price-panel";
import { PriceTable } from "@/components/price-table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { Driver, Scan } from "@/lib/api/client";
import { cn } from "@/lib/utils";

/**
 * One scan's sellers, as a line of dots and as a table that move together:
 * pointing at a row picks out its dot, and picking a dot marks its row.
 */
export function ScanExplorer({
  scan,
  aside,
  notes,
}: {
  scan: Scan;
  /** The written recommendation, beside the listings. */
  aside: React.ReactNode;
  notes: React.ReactNode;
}) {
  const [activeId, setActiveId] = useState<string | null>(null);
  const [wanted, setWanted] = useState<Driver["driver"][]>([]);

  const offered = countDrivers(scan);
  const others = scan.variantRows.length + scan.usedRows.length > 0;
  const rows = scan.rows.filter((row) =>
    wanted.every((driver) => row.drivers.some((evidence) => evidence.driver === driver)),
  );

  return (
    <>
      <PricePanel
        scan={scan}
        activeId={activeId}
        onSelect={setActiveId}
        title={<h1 className="text-balance">{scan.product}</h1>}
      />

      {scan.rows.length === 0 && !others ? (
        notes
      ) : (
        <div className={cn("grid items-start gap-6", aside && "xl:grid-cols-[minmax(0,1fr)_22rem]")}>
          <Tabs defaultValue="listings" className="min-w-0 gap-4">
            {!others && <h2 className="text-xl font-semibold tracking-tight">Sellers</h2>}
            <div className={cn("max-w-full overflow-x-auto", !others && "hidden")}>
              <TabsList>
                <TabsTrigger value="listings">
                  New <Count>{scan.rows.length}</Count>
                </TabsTrigger>
                {scan.variantRows.length > 0 && (
                  <TabsTrigger value="variants">
                    Other configurations <Count>{scan.variantRows.length}</Count>
                  </TabsTrigger>
                )}
                {scan.usedRows.length > 0 && (
                  <TabsTrigger value="used">
                    Used <Count>{scan.usedRows.length}</Count>
                  </TabsTrigger>
                )}
              </TabsList>
            </div>

            <TabsContent value="listings" className="flex flex-col gap-4">
              {offered.length > 0 && (
                <div
                  className="flex flex-wrap items-center gap-2"
                  role="group"
                  aria-label="Show only sellers with"
                >
                  <span className="mr-1 text-muted-foreground">Show only</span>
                  {offered.map(([driver, count]) => {
                    const on = wanted.includes(driver);
                    return (
                      <button
                        key={driver}
                        type="button"
                        aria-pressed={on}
                        onClick={() =>
                          setWanted(on ? wanted.filter((item) => item !== driver) : [...wanted, driver])
                        }
                        className={cn(
                          "h-8 rounded-md border px-2.5 transition-colors outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                          on ? "border-primary bg-primary text-primary-foreground" : "hover:bg-accent",
                        )}
                      >
                        {DRIVER_LABELS[driver]}{" "}
                        <span className={cn("figures", !on && "text-muted-foreground")}>{count}</span>
                      </button>
                    );
                  })}
                </div>
              )}

              {rows.length > 0 ? (
                <PriceTable rows={rows} activeId={activeId} onSelect={setActiveId} />
              ) : (
                <div className="rounded-xl border border-dashed px-4 py-8 text-center text-muted-foreground">
                  {scan.rows.length === 0 ? (
                    "No seller listed this with a price we could read."
                  ) : (
                    <>
                      No single seller offers all of these.{" "}
                      <button
                        type="button"
                        onClick={() => setWanted([])}
                        className="font-medium text-foreground underline underline-offset-4"
                      >
                        Show every seller
                      </button>
                    </>
                  )}
                </div>
              )}
              {notes}
            </TabsContent>

            <TabsContent value="variants" className="flex flex-col gap-4">
              <p className="max-w-[70ch] text-muted-foreground">
                Close to what you scanned but a different processor, memory or storage. Shown for
                context; they never set the price.
              </p>
              <PriceTable rows={scan.variantRows} rank="aside" />
            </TabsContent>

            <TabsContent value="used" className="flex flex-col gap-4">
              <p className="max-w-[70ch] text-muted-foreground">
                Priced separately. A used unit is the same product at a different price, not a cheaper
                way to buy a new one.
              </p>
              <PriceTable rows={scan.usedRows} rank="aside" />
            </TabsContent>
          </Tabs>

          {aside}
        </div>
      )}
    </>
  );
}

function Count({ children }: { children: React.ReactNode }) {
  return <span className="figures text-muted-foreground">{children}</span>;
}

/** What the sellers state, most common first, with how many state it. */
function countDrivers(scan: Scan): [Driver["driver"], number][] {
  const counts = new Map<Driver["driver"], number>();
  for (const row of scan.rows) {
    for (const driver of new Set(row.drivers.map((evidence) => evidence.driver))) {
      counts.set(driver, (counts.get(driver) ?? 0) + 1);
    }
  }
  return [...counts].sort((a, b) => b[1] - a[1]);
}
