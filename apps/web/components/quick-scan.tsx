"use client";

import { ScanDropzone } from "@/components/scan-dropzone";
import { ScanSteps } from "@/components/scan-steps";
import { useScan } from "@/lib/use-scan";

/** A scan started from the overview: the drop area turns into its progress. */
export function QuickScan({ className }: { className?: string }) {
  const scan = useScan();
  const idle = !scan.running && !scan.error && scan.lines.length === 0;

  return idle ? <ScanDropzone scan={scan} className={className} /> : <ScanSteps scan={scan} className={className} />;
}
