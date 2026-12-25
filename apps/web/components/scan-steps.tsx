"use client";

import {
  CircleCheckIcon,
  CircleDashedIcon,
  CircleMinusIcon,
  CircleXIcon,
  LoaderCircleIcon,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import type { ScanRun } from "@/lib/use-scan";
import { cn } from "@/lib/utils";

const STEPS = [
  { key: "ingest", label: "Read the file" },
  { key: "vision", label: "Identify the product" },
  { key: "ocr", label: "Read the text on it" },
  { key: "extract", label: "Describe what to look for" },
  { key: "search", label: "Search Nepali sellers" },
  { key: "match", label: "Check they are the same product" },
  { key: "reason", label: "Compare and explain" },
] as const;

/**
 * A scan as it runs. Every step is listed from the start so somebody watching
 * knows what is left, and each finished one carries the server's own wording
 * and the time it took. Without that, a search taking forty seconds looks
 * stuck, and is not.
 */
export function ScanSteps({ scan, className }: { scan: ScanRun; className?: string }) {
  const { running, lines, error, elapsed, file } = scan;
  const byStage = new Map(lines.map((line) => [line.stage, line]));
  const next = STEPS.find((step) => !byStage.has(step.key))?.key;

  return (
    <div className={cn("flex min-w-0 flex-col rounded-xl border p-5", className)}>
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="truncate text-lg font-semibold">
          {error ? "The scan stopped" : running ? "Scanning" : lines.length ? "Finished" : "What happens next"}
        </h2>
        {(running || lines.length > 0) && (
          <span className="figures shrink-0 text-sm text-muted-foreground">{(elapsed / 1000).toFixed(1)} s</span>
        )}
      </div>
      <p className="truncate text-sm text-muted-foreground">
        {file && (running || error) ? file : "Usually under a minute."}
      </p>
      {running && (
        <Progress
          value={(byStage.size / STEPS.length) * 100}
          aria-label="Scan progress"
          className="mt-4 h-1.5"
        />
      )}

      <ol className="mt-3">
        {STEPS.map((step) => {
          const line = byStage.get(step.key);
          const current = step.key === next;
          const active = running && current;
          const stopped = error !== null && !running && current && file !== null;
          return (
            <li key={step.key} className="grid grid-cols-[1.25rem_minmax(0,1fr)_auto] items-start gap-2.5 py-1.5">
              <StepIcon status={stopped ? "failed" : line?.status} active={active} />
              <div className="min-w-0 text-sm">
                <div className={cn(!line && !active && !stopped && "text-muted-foreground", active && "font-medium")}>
                  {step.label}
                </div>
                {line && <div className="truncate text-xs text-muted-foreground">{line.detail}</div>}
              </div>
              <span className="figures pt-0.5 text-xs text-muted-foreground">
                {line ? `${(line.at / 1000).toFixed(1)} s` : ""}
              </span>
            </li>
          );
        })}
      </ol>

      {error && (
        <div role="alert" className="mt-3 border-t pt-4">
          <p className="text-sm text-destructive">{error}</p>
          <Button variant="outline" size="sm" className="mt-3" onClick={scan.reset}>
            Choose another file
          </Button>
        </div>
      )}
    </div>
  );
}

function StepIcon({ status, active }: { status?: string; active: boolean }) {
  const base = "mt-0.5 size-4";
  if (active) return <LoaderCircleIcon className={cn(base, "animate-spin text-primary")} aria-label="Running" />;
  if (status === "succeeded") return <CircleCheckIcon className={cn(base, "text-success")} aria-label="Done" />;
  if (status === "failed") return <CircleXIcon className={cn(base, "text-destructive")} aria-label="Failed" />;
  if (status === "skipped")
    return <CircleMinusIcon className={cn(base, "text-muted-foreground")} aria-label="Not needed" />;
  return <CircleDashedIcon className={cn(base, "text-muted-foreground/60")} aria-label="Waiting" />;
}
