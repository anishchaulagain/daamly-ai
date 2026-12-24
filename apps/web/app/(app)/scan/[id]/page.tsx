import { CircleAlertIcon, SparklesIcon } from "lucide-react";
import { notFound, redirect } from "next/navigation";
import { PriceChart } from "@/components/price-chart";
import { PriceTable } from "@/components/price-table";
import { RetryScan } from "@/components/retry-scan";
import { ScanStatus } from "@/components/scan-status";
import { SiteHeader } from "@/components/site-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { getScan } from "@/lib/api/client";
import type { Scan } from "@/lib/api/client";
import { ago, npr, percent } from "@/lib/format";
import { sessionToken } from "@/lib/session";

export async function generateMetadata({ params }: { params: Promise<{ id: string }> }) {
  const token = await sessionToken();
  const { id } = await params;
  const scan = token ? await getScan(token, id) : null;
  return { title: scan?.ok ? scan.value.product : "Scan" };
}

/** One scan: its numbers, the chart, the explanation, then every listing. */
export default async function ScanPage({ params }: { params: Promise<{ id: string }> }) {
  const token = await sessionToken();
  if (!token) redirect("/signin");

  const { id } = await params;
  const result = await getScan(token, id);

  if (!result.ok) {
    if (result.error.kind === "unauthorized") redirect("/signin");
    // Another user's scan and one that never existed answer identically, so
    // the id in the URL is not worth probing.
    notFound();
  }

  const scan = result.value;
  const found = scan.rows.length > 0;

  return (
    <>
      <SiteHeader
        trail={[{ label: "Overview", href: "/" }, { label: scan.product }]}
        actions={<ScanStatus status={scan.status} />}
      />

      <div className="flex flex-1 flex-col gap-4 p-4 md:gap-6 lg:p-6">
        {scan.failureReason && (
          <Alert variant="destructive">
            <CircleAlertIcon />
            <AlertTitle>This scan stopped early</AlertTitle>
            <AlertDescription>
              <p>{scan.failureReason}</p>
              {scan.canRetry ? (
                <div className="mt-2">
                  <RetryScan scanId={scan.id} />
                </div>
              ) : (
                <p>To try again, upload the file in a new scan.</p>
              )}
            </AlertDescription>
          </Alert>
        )}

        <Facts scan={scan} />

        {found && <PriceChart rows={scan.rows} summary={scan.summary} quotedNpr={scan.quotedNpr} />}

        <Verdict scan={scan} />

        <Tabs defaultValue="listings">
          <TabsList>
            <TabsTrigger value="listings">
              Listings <Badge variant="secondary">{scan.rows.length}</Badge>
            </TabsTrigger>
            {scan.variantRows.length > 0 && (
              <TabsTrigger value="variants">
                Other configurations <Badge variant="secondary">{scan.variantRows.length}</Badge>
              </TabsTrigger>
            )}
            {scan.usedRows.length > 0 && (
              <TabsTrigger value="used">
                Used <Badge variant="secondary">{scan.usedRows.length}</Badge>
              </TabsTrigger>
            )}
          </TabsList>

          <TabsContent value="listings" className="flex flex-col gap-3">
            {found ? (
              <PriceTable rows={scan.rows} />
            ) : (
              <p className="text-sm text-muted-foreground">
                No seller listed this with a price we could read.
              </p>
            )}
            <Footnotes scan={scan} />
          </TabsContent>

          <TabsContent value="variants" className="flex flex-col gap-3">
            <p className="text-sm text-muted-foreground">
              Close to what you scanned but a different processor, memory or storage. Shown for
              context; they never set the price.
            </p>
            <PriceTable rows={scan.variantRows} rank="aside" />
          </TabsContent>

          <TabsContent value="used" className="flex flex-col gap-3">
            <p className="text-sm text-muted-foreground">
              Priced separately. A used unit is the same product at a different price, not a cheaper
              way to buy a new one.
            </p>
            <PriceTable rows={scan.usedRows} rank="aside" />
          </TabsContent>
        </Tabs>
      </div>
    </>
  );
}

function Facts({ scan }: { scan: Scan }) {
  const { lowNpr, medianNpr, spreadPct, count } = scan.summary;
  const facts: [string, string][] = [
    ["Best price", lowNpr !== null ? npr(lowNpr) : "—"],
    ["Typical", medianNpr !== null ? npr(medianNpr) : "—"],
    ["Spread", spreadPct !== null ? percent(spreadPct) : "—"],
    ["Sellers compared", String(count)],
    ["You were quoted", scan.quotedNpr !== null ? npr(scan.quotedNpr) : "—"],
    ["Scanned", ago(scan.observedAt)],
  ];

  return (
    <Card className="py-0">
      <dl className="grid grid-cols-2 divide-x divide-y sm:grid-cols-3 lg:grid-cols-6 lg:divide-y-0">
        {facts.map(([label, value]) => (
          <div key={label} className="px-4 py-3">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="figures mt-1 truncate font-medium">{value}</dd>
          </div>
        ))}
      </dl>
      {scan.cachedReason && (
        <div className="border-t px-4 py-2 text-xs text-muted-foreground">{scan.cachedReason}</div>
      )}
    </Card>
  );
}

function Verdict({ scan }: { scan: Scan }) {
  const { verdict } = scan;
  if (scan.rows.length === 0) return null;

  if (!verdict.isGrounded) {
    return (
      <Alert>
        <SparklesIcon />
        <AlertTitle>No written explanation this time</AlertTitle>
        <AlertDescription>
          Every free model was busy. The prices above are measured, not written, and are unaffected.
        </AlertDescription>
      </Alert>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <SparklesIcon className="size-4" />
          Recommendation
        </CardTitle>
        <CardDescription>{verdict.recommendation}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4 text-sm">
        <p className="max-w-[75ch] leading-relaxed">{verdict.spreadExplanation}</p>
        {verdict.caveats.length > 0 && (
          <ul className="max-w-[75ch] list-disc space-y-1 pl-5 text-muted-foreground">
            {verdict.caveats.map((caveat) => (
              <li key={caveat}>{caveat}</li>
            ))}
          </ul>
        )}
      </CardContent>
      <CardFooter className="text-xs text-muted-foreground">
        Written by {verdict.modelUsed ?? "a free model"} from the measured prices above.
      </CardFooter>
    </Card>
  );
}

function Footnotes({ scan }: { scan: Scan }) {
  const social = scan.socialRows.length;
  if (social === 0 && scan.undisclosedCount === 0) return null;

  return (
    <div className="space-y-1 text-sm text-muted-foreground">
      {social > 0 && (
        <p>
          {social === 1 ? "1 post" : `${social} posts`} on Facebook, Instagram or TikTok mention this.
          Social prices go stale and are often &ldquo;inbox&rdquo;, so they are not compared.
        </p>
      )}
      {scan.undisclosedCount > 0 && (
        <p>
          {scan.undisclosedCount === 1 ? "1 more seller" : `${scan.undisclosedCount} more sellers`} listed
          this without a price.
        </p>
      )}
    </div>
  );
}
