"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { watchScan } from "@/lib/api/client";
import type { Job, ScanProgress } from "@/lib/api/client";

const MAX_BYTES = 15 * 1024 * 1024;

export type ScanLine = { stage: string; status: string; detail: string; at: number };

export type ScanRun = {
  file: string | null;
  running: boolean;
  lines: ScanLine[];
  error: string | null;
  /** Milliseconds since the upload began, or how long it took. */
  elapsed: number;
  start: (chosen: File) => Promise<void>;
  reset: () => void;
};

/**
 * Starting a scan and following it to the end, for whichever page the file
 * was dropped on. When it finishes, the result opens.
 *
 * The upload goes to this app's own route, so the session token stays in a
 * cookie no script here can read.
 */
export function useScan(): ScanRun {
  const router = useRouter();
  const stop = useRef<(() => void) | null>(null);
  const started = useRef(0);
  // Read by the paste listener, which would otherwise see an old `running`.
  const busy = useRef(false);

  const [file, setFile] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [lines, setLines] = useState<ScanLine[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(0);

  // A page left open would otherwise hold the stream until the scan ends.
  useEffect(() => () => stop.current?.(), []);

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(timer);
  }, [running]);

  const start = useCallback(
    async (chosen: File) => {
      if (busy.current) return;

      const fail = (reason: string) => {
        busy.current = false;
        setRunning(false);
        setError(reason);
      };

      setFile(chosen.name);
      setLines([]);

      // Checked here so an oversized phone video fails in a moment rather
      // than after uploading fifteen megabytes to be refused.
      if (chosen.size > MAX_BYTES) {
        fail("That file is over 15 MB. A photo straight from a phone is usually well under.");
        return;
      }

      busy.current = true;
      setRunning(true);
      setError(null);
      started.current = Date.now();
      setNow(started.current);

      const form = new FormData();
      form.append("file", chosen);

      let job: Job;
      try {
        const response = await fetch("/api/scans", { method: "POST", body: form });
        if (!response.ok) {
          const body = (await response.json()) as { error?: string };
          fail(body.error ?? "The scan could not start.");
          return;
        }
        job = (await response.json()) as Job;
      } catch {
        fail("The file could not be sent. Check your connection and try again.");
        return;
      }

      stop.current = watchScan(`/api/scans/jobs/${job.jobId}/events`, (progress: ScanProgress) => {
        if (progress.kind === "stage") {
          setLines((previous) => [...previous, { ...progress.event, at: Date.now() - started.current }]);
          return;
        }
        if (progress.kind === "failed") {
          fail(progress.reason);
          // The stopped scan is in the history now, where it can be retried.
          router.refresh();
          return;
        }
        toast.success(progress.cached ? "Answered from an earlier scan" : "Scan finished");
        router.push(`/scan/${progress.scanId}`);
        router.refresh();
      });
    },
    [router],
  );

  const reset = useCallback(() => {
    if (busy.current) return;
    setFile(null);
    setLines([]);
    setError(null);
  }, []);

  const elapsed = running ? now - started.current : (lines.at(-1)?.at ?? 0);
  return { file, running, lines, error, elapsed, start, reset };
}
