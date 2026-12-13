"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { watchScan } from "@/lib/api/client";
import type { Job, ScanProgress } from "@/lib/api/client";

/**
 * Starting a scan.
 *
 * The page is a single question — what is this? — so it is a single target.
 * The stages are listed before anything is uploaded rather than appearing one
 * by one: a scan takes the better part of a minute, and somebody watching a
 * blank screen does not know whether it is working. Seven named steps say
 * what is happening and roughly how much is left.
 *
 * The upload goes to this app's own route rather than to the API, so the
 * session token stays in a cookie no script here can read.
 */

const STAGES = [
  { key: "ingest", label: "Read the file", detail: "Rotate, resize, fingerprint" },
  { key: "vision", label: "Identify the product", detail: "One vision model call" },
  { key: "ocr", label: "Read the text on it", detail: "Model numbers, prices, barcodes" },
  { key: "extract", label: "Describe what to look for", detail: "Brand, model, configuration" },
  { key: "search", label: "Search Nepali sellers", detail: "Marketplaces and retailers" },
  { key: "match", label: "Check they are the same product", detail: "Identifiers, then titles" },
  { key: "reason", label: "Compare and explain", detail: "Spread, drivers, best deal" },
] as const;

type Progress = { stage: string; detail: string; status: string };

export default function NewScan() {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const stopWatching = useRef<(() => void) | null>(null);

  const [over, setOver] = useState(false);
  const [running, setRunning] = useState(false);
  const [seen, setSeen] = useState<Progress[]>([]);
  const [error, setError] = useState<string | null>(null);

  // A scan page left open would hold the stream until the scan ends.
  useEffect(() => () => stopWatching.current?.(), []);

  async function start(file: File) {
    if (running) return;

    setRunning(true);
    setError(null);
    setSeen([]);

    const form = new FormData();
    form.append("file", file);

    const response = await fetch("/api/scans", { method: "POST", body: form });

    if (!response.ok) {
      const body = (await response.json()) as { error?: string };
      setError(body.error ?? "Could not start the scan.");
      setRunning(false);
      return;
    }

    const job = (await response.json()) as Job;

    stopWatching.current = watchScan(`/api/scans/jobs/${job.jobId}/events`, (progress) =>
      handle(progress),
    );
  }

  function handle(progress: ScanProgress) {
    if (progress.kind === "stage") {
      setSeen((previous) => [...previous, progress.event]);
      return;
    }

    if (progress.kind === "failed") {
      setError(progress.reason);
      setRunning(false);
      return;
    }

    router.push(`/scan/${progress.scanId}`);
    router.refresh();
  }

  const reached = new Map(seen.map((event) => [event.stage, event.status]));
  const current = seen.length > 0 ? seen[seen.length - 1].stage : null;

  return (
    <>
      <header className="mt-10">
        <h1 className="text-2xl font-extrabold">What is this?</h1>
        <p className="mt-2 max-w-[56ch] text-ink-soft">
          A photo of the product, a screenshot of a listing, or a shop quotation as a PDF. You do
          not need to know the model name — that is the part we work out.
        </p>
      </header>

      <button
        type="button"
        onClick={() => (running ? undefined : input.current?.click())}
        onDragOver={(event) => {
          event.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setOver(false);
          const file = event.dataTransfer.files[0];
          if (file) void start(file);
        }}
        disabled={running}
        className={`mt-8 flex w-full flex-col items-center justify-center rounded-sm border-2 border-dashed px-6 py-16 transition-colors ${
          over ? "border-brass bg-brass/8" : "border-rule hover:border-verdigris-lift"
        } ${running ? "cursor-default opacity-60" : "cursor-pointer"}`}
      >
        <span className="text-lg font-semibold">
          {running ? "Working on it" : "Drop a photo, screenshot or PDF"}
        </span>
        <span className="mt-1 text-sm text-ink-faint">
          {running ? "This takes about half a minute" : "or choose a file"}
        </span>
      </button>

      <input
        ref={input}
        type="file"
        accept="image/*,application/pdf"
        className="sr-only"
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) void start(file);
        }}
      />

      {error && (
        <p role="alert" className="mt-6 border-l-2 border-rust pl-4 text-ink-soft">
          {error}
        </p>
      )}

      <ol className="mt-12">
        {STAGES.map((item) => {
          const status = reached.get(item.key);
          const done = status === "succeeded" || status === "skipped";
          const failed = status === "failed";
          const active = current === item.key && !done;

          // The server sends the line to show; the list below is only what
          // to expect before anything has happened.
          const detail = seen.find((event) => event.stage === item.key)?.detail ?? item.detail;

          return (
            <li
              key={item.key}
              className={`flex items-baseline gap-4 border-b border-rule py-3 ${
                running && !done && !active && !failed ? "opacity-40" : ""
              }`}
            >
              <span
                className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${
                  failed
                    ? "bg-rust"
                    : done
                      ? "bg-verdigris"
                      : active
                        ? "bg-brass"
                        : "bg-rule"
                }`}
              />
              <span className={`flex-1 ${active ? "font-semibold" : ""}`}>{item.label}</span>
              <span className="text-right text-sm text-ink-faint">{detail}</span>
            </li>
          );
        })}
      </ol>

      <p className="mt-6 max-w-[60ch] text-sm text-ink-faint">
        Scanning the same thing twice costs nothing — the second one is answered from the first.
      </p>
    </>
  );
}
