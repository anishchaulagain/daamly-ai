"use client";

import { LoaderCircleIcon, RotateCwIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { watchScan } from "@/lib/api/client";
import type { Job, ScanProgress } from "@/lib/api/client";

/**
 * Tries a scan that stopped early again.
 *
 * The API kept the original upload, so nothing has to be chosen again, and
 * every step that already finished is reused: a retry after a failed search
 * spends no model requests at all. While it runs, the button carries the
 * step the server last reported, so it never looks stuck.
 */
export function RetryScan({ scanId }: { scanId: string }) {
  const router = useRouter();
  const stop = useRef<(() => void) | null>(null);
  const [running, setRunning] = useState(false);
  const [step, setStep] = useState<string | null>(null);

  useEffect(() => () => stop.current?.(), []);

  async function retry() {
    setRunning(true);
    setStep(null);

    const response = await fetch(`/api/scans/${scanId}/retry`, { method: "POST" });
    if (!response.ok) {
      const body = (await response.json()) as { error?: string };
      toast.error(body.error ?? "The scan could not be tried again.");
      setRunning(false);
      return;
    }

    const job = (await response.json()) as Job;
    stop.current = watchScan(`/api/scans/jobs/${job.jobId}/events`, (progress: ScanProgress) => {
      if (progress.kind === "stage") {
        setStep(progress.event.detail);
        return;
      }
      setRunning(false);
      if (progress.kind === "failed") {
        toast.error(progress.reason);
      }
      // Finished or stopped again: the page reloads either way, and shows
      // the new result or the new reason.
      router.refresh();
    });
  }

  return (
    <Button
      size="sm"
      variant="outline"
      className="text-foreground"
      onClick={() => void retry()}
      disabled={running}
    >
      {running ? <LoaderCircleIcon className="animate-spin" /> : <RotateCwIcon />}
      <span className="max-w-64 truncate">{running ? (step ?? "Starting again") : "Try again"}</span>
    </Button>
  );
}
