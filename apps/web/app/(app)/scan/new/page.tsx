"use client";

import { CircleCheckIcon, CircleDashedIcon, CircleMinusIcon, CircleXIcon, LoaderCircleIcon, UploadIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { SiteHeader } from "@/components/site-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { watchScan } from "@/lib/api/client";
import type { Job, ScanProgress } from "@/lib/api/client";
import { cn } from "@/lib/utils";

/**
 * Starting a scan and watching it run.
 *
 * The seven steps are a build log, and are drawn as one: every step listed
 * before the upload so somebody watching knows what is left, each finished
 * line carrying the server's own wording and the seconds it took. A scan
 * sitting on "Search" for forty seconds looks stuck without that, and is not.
 *
 * The upload goes to this app's own route, so the session token stays in a
 * cookie no script here can read.
 */

const STEPS = [
  { key: "ingest", label: "Read the file" },
  { key: "vision", label: "Identify the product" },
  { key: "ocr", label: "Read the text on it" },
  { key: "extract", label: "Describe what to look for" },
  { key: "search", label: "Search Nepali sellers" },
  { key: "match", label: "Check they are the same product" },
  { key: "reason", label: "Compare and explain" },
] as const;

const ACCEPTED = "image/*,application/pdf";
const MAX_BYTES = 15 * 1024 * 1024;

type Line = { stage: string; status: string; detail: string; at: number };

export default function NewScan() {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const stop = useRef<(() => void) | null>(null);
  const started = useRef(0);

  const [over, setOver] = useState(false);
  const [file, setFile] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [lines, setLines] = useState<Line[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(0);

  // A page left open would otherwise hold the stream until the scan ends.
  useEffect(() => () => stop.current?.(), []);

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(timer);
  }, [running]);

  async function start(chosen: File) {
    if (running) return;

    // Checked here so an oversized phone video fails in a moment rather than
    // after uploading fifteen megabytes to be refused.
    if (chosen.size > MAX_BYTES) {
      setError("That file is over 15 MB. A photo straight from a phone is usually well under.");
      return;
    }

    setFile(chosen.name);
    setRunning(true);
    setError(null);
    setLines([]);
    started.current = Date.now();
    setNow(started.current);

    const form = new FormData();
    form.append("file", chosen);
    const response = await fetch("/api/scans", { method: "POST", body: form });

    if (!response.ok) {
      const body = (await response.json()) as { error?: string };
      setError(body.error ?? "The scan could not start.");
      setRunning(false);
      return;
    }

    const job = (await response.json()) as Job;
    stop.current = watchScan(`/api/scans/jobs/${job.jobId}/events`, handle);
  }

  function handle(progress: ScanProgress) {
    if (progress.kind === "stage") {
      setLines((previous) => [...previous, { ...progress.event, at: Date.now() - started.current }]);
      return;
    }

    if (progress.kind === "failed") {
      setError(progress.reason);
      setRunning(false);
      return;
    }

    toast.success(progress.cached ? "Answered from an earlier scan" : "Scan finished");
    router.push(`/scan/${progress.scanId}`);
    router.refresh();
  }

  const byStage = new Map(lines.map((line) => [line.stage, line]));
  const current = running ? STEPS.find((step) => !byStage.has(step.key))?.key : undefined;
  const elapsed = running ? now - started.current : (lines.at(-1)?.at ?? 0);

  return (
    <>
      <SiteHeader trail={[{ label: "Overview", href: "/" }, { label: "New scan" }]} />

      <div className="flex flex-1 flex-col gap-4 p-4 md:gap-6 lg:p-6">
        <Card>
          <CardHeader>
            <CardTitle>Scan a product</CardTitle>
            <CardDescription>
              A photo of the product, a screenshot of a listing, or a shop&rsquo;s quotation as a PDF. You
              don&rsquo;t need to know the model name — that&rsquo;s the part Daamly works out.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div
              onDragOver={(event) => {
                event.preventDefault();
                if (!running) setOver(true);
              }}
              onDragLeave={() => setOver(false)}
              onDrop={(event) => {
                event.preventDefault();
                setOver(false);
                const dropped = event.dataTransfer.files[0];
                if (dropped && !running) void start(dropped);
              }}
              className={cn(
                "flex flex-col items-center justify-center rounded-lg border border-dashed px-6 py-12 text-center transition-colors",
                over ? "border-primary bg-muted" : "border-input",
              )}
            >
              <div className="flex size-11 items-center justify-center rounded-full border bg-muted">
                <UploadIcon className="size-5 text-muted-foreground" />
              </div>
              <p className="mt-4 font-medium">{running ? `Scanning ${file}` : "Drag a file here"}</p>
              <p className="mt-1 text-sm text-muted-foreground">
                {running ? "Usually under a minute." : "JPG, PNG, HEIC or PDF, up to 15 MB."}
              </p>
              <Button variant="outline" className="mt-5" disabled={running} onClick={() => input.current?.click()}>
                Choose file
              </Button>
              <input
                ref={input}
                type="file"
                accept={ACCEPTED}
                className="sr-only"
                onChange={(event) => {
                  const chosen = event.target.files?.[0];
                  if (chosen) void start(chosen);
                  event.target.value = "";
                }}
              />
            </div>
          </CardContent>
        </Card>

        {error && (
          <Alert variant="destructive">
            <CircleXIcon />
            <AlertTitle>The scan didn&rsquo;t finish</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        <Card>
          <CardHeader>
            <CardTitle>Scan log</CardTitle>
            <CardDescription>
              {running
                ? "Each step reports as it finishes."
                : lines.length
                  ? "Finished."
                  : "Choose a file to start."}
            </CardDescription>
            <CardAction className="flex items-center gap-2">
              {(running || lines.length > 0) && (
                <span className="font-mono text-xs text-muted-foreground">{(elapsed / 1000).toFixed(1)}s</span>
              )}
              <Badge variant="outline" className="gap-1.5 font-normal">
                <span
                  className={cn(
                    "size-2 rounded-full",
                    error ? "bg-destructive" : running ? "animate-pulse bg-warning" : lines.length ? "bg-success" : "bg-muted-foreground",
                  )}
                />
                {error ? "Failed" : running ? "Scanning" : lines.length ? "Done" : "Waiting"}
              </Badge>
            </CardAction>
          </CardHeader>
          <CardContent className="flex flex-col gap-1">
            {(running || lines.length > 0) && (
              <Progress value={(byStage.size / STEPS.length) * 100} className="mb-3 h-1" />
            )}
            <ol>
              {STEPS.map((step) => {
                const line = byStage.get(step.key);
                const active = step.key === current;
                return (
                  <li key={step.key} className="grid grid-cols-[1.25rem_minmax(0,1fr)_auto] items-start gap-3 py-2">
                    <StepIcon status={line?.status} active={active} />
                    <div className="min-w-0">
                      <div className={cn("text-sm", !line && !active && "text-muted-foreground")}>{step.label}</div>
                      {line && (
                        <div className="mt-0.5 truncate font-mono text-xs text-muted-foreground">{line.detail}</div>
                      )}
                    </div>
                    <span className="pt-0.5 font-mono text-xs text-muted-foreground">
                      {line ? `${(line.at / 1000).toFixed(1)}s` : ""}
                    </span>
                  </li>
                );
              })}
            </ol>
          </CardContent>
        </Card>

        <p className="text-sm text-muted-foreground">
          Scanning the same file again is answered from the first scan and costs nothing.
        </p>
      </div>
    </>
  );
}

function StepIcon({ status, active }: { status?: string; active: boolean }) {
  const base = "mt-0.5 size-4";
  if (active) return <LoaderCircleIcon className={cn(base, "animate-spin")} aria-label="Running" />;
  if (status === "succeeded") return <CircleCheckIcon className={cn(base, "text-success")} aria-label="Done" />;
  if (status === "failed") return <CircleXIcon className={cn(base, "text-destructive")} aria-label="Failed" />;
  if (status === "skipped")
    return <CircleMinusIcon className={cn(base, "text-muted-foreground")} aria-label="Not needed" />;
  return <CircleDashedIcon className={cn(base, "text-muted-foreground/50")} aria-label="Waiting" />;
}
