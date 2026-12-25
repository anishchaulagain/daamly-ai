"use client";

import { ScanDropzone } from "@/components/scan-dropzone";
import { ScanSteps } from "@/components/scan-steps";
import { SiteHeader } from "@/components/site-header";
import { useScan } from "@/lib/use-scan";

/** Starting a scan, with the steps it will take beside the drop area. */
export default function NewScan() {
  const scan = useScan();

  return (
    <>
      <SiteHeader trail={[{ label: "Overview", href: "/" }, { label: "New scan" }]} />

      <div className="flex w-full max-w-6xl flex-1 flex-col gap-6 p-4 lg:p-8">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Scan a product</h1>
          <p className="mt-1 max-w-[65ch] text-muted-foreground">
            You don&rsquo;t need to know the model name. Daamly works that out, then finds what Nepali
            sellers charge for it.
          </p>
        </div>

        <div className="grid items-stretch gap-6 lg:grid-cols-[minmax(0,1fr)_24rem]">
          <ScanDropzone scan={scan} className="min-h-72" />
          <ScanSteps scan={scan} />
        </div>

        <p className="text-sm text-muted-foreground">
          Scanning the same file again is answered from the first scan and costs nothing.
        </p>
      </div>
    </>
  );
}
