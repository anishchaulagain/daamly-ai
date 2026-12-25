import { CircleAlertIcon } from "lucide-react";
import { notFound, redirect } from "next/navigation";
import { RetryScan } from "@/components/retry-scan";
import { ScanExplorer } from "@/components/scan-explorer";
import { ScanStatus } from "@/components/scan-status";
import { SiteHeader } from "@/components/site-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { getScan } from "@/lib/api/client";
import type { Scan } from "@/lib/api/client";
import { ago } from "@/lib/format";
import { sessionToken } from "@/lib/session";

export async function generateMetadata({ params }: { params: Promise<{ id: string }> }) {
  const token = await sessionToken();
  const { id } = await params;
  const scan = token ? await getScan(token, id) : null;
  return { title: scan?.ok ? scan.value.product : "Scan" };
}

/** One scan: the price panel, then every listing with the explanation beside it. */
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

  return (
    <>
      <SiteHeader
        trail={[{ label: "Overview", href: "/" }, { label: scan.product }]}
        actions={<ScanStatus status={scan.status} />}
      />

      <div className="flex w-full max-w-7xl flex-1 flex-col gap-6 p-4 lg:p-8">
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

        {/* Keyed so a retry that finds prices starts the page fresh. */}
        <ScanExplorer
          key={`${scan.id}-${scan.observedAt}`}
          scan={scan}
          aside={scan.rows.length > 0 ? <Recommendation scan={scan} /> : null}
          notes={<Notes scan={scan} />}
        />
      </div>
    </>
  );
}

function Recommendation({ scan }: { scan: Scan }) {
  const { verdict } = scan;

  if (!verdict.isGrounded) {
    return (
      <section className="rounded-xl bg-muted p-5 text-sm">
        <h2 className="text-lg font-semibold">No written explanation</h2>
        <p className="mt-1 text-muted-foreground">
          The model did not answer this time. The prices are measured, not written, so they are
          unaffected.
        </p>
      </section>
    );
  }

  return (
    <section className="rounded-xl bg-muted p-5 text-sm">
      <h2 className="text-lg font-semibold">Recommendation</h2>
      <p className="mt-2 text-base leading-relaxed">{verdict.recommendation}</p>
      <h3 className="mt-5 font-semibold">Why prices differ</h3>
      <p className="mt-1 leading-relaxed text-muted-foreground">{verdict.spreadExplanation}</p>
      {verdict.caveats.length > 0 && (
        <>
          <h3 className="mt-5 font-semibold">Before you buy</h3>
          <ul className="mt-1 list-disc space-y-1 pl-4 leading-relaxed text-muted-foreground">
            {verdict.caveats.map((caveat) => (
              <li key={caveat}>{caveat}</li>
            ))}
          </ul>
        </>
      )}
      <p className="mt-5 border-t pt-3 text-xs text-muted-foreground">
        Written by {verdict.modelUsed ?? "a model"} from the prices on this page.
      </p>
    </section>
  );
}

function Notes({ scan }: { scan: Scan }) {
  const social = scan.socialRows.length;

  return (
    <div className="max-w-[75ch] space-y-1 text-sm text-muted-foreground">
      {scan.rows.length > 0 && (
        <p>Prices are from {ago(scan.observedAt)}. Check the listing before you pay.</p>
      )}
      {scan.cachedReason && <p>{scan.cachedReason}</p>}
      {social > 0 && (
        <p>
          {social === 1 ? "1 post" : `${social} posts`} on Facebook, Instagram or TikTok mention this.
          Social prices go stale and are often &ldquo;inbox&rdquo;, so they are not compared.
        </p>
      )}
      {scan.undisclosedCount > 0 && (
        <p>
          {scan.undisclosedCount === 1 ? "1 more seller" : `${scan.undisclosedCount} more sellers`}{" "}
          listed this without a price.
        </p>
      )}
    </div>
  );
}
