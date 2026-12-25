"use client";

import { UploadIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { ScanRun } from "@/lib/use-scan";
import { cn } from "@/lib/utils";

const ACCEPTED = "image/*,application/pdf";

/**
 * Where a file goes in: dropped, chosen, or pasted. Pasting matters because
 * much of what people want checked is a screenshot of somebody's listing.
 */
export function ScanDropzone({ scan, className }: { scan: ScanRun; className?: string }) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const { start, running } = scan;

  useEffect(() => {
    function paste(event: ClipboardEvent) {
      const pasted = event.clipboardData?.files[0];
      if (!pasted) return;
      event.preventDefault();
      void start(pasted);
    }
    window.addEventListener("paste", paste);
    return () => window.removeEventListener("paste", paste);
  }, [start]);

  return (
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
        if (dropped) void start(dropped);
      }}
      className={cn(
        "flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-10 text-center transition-colors",
        over ? "border-primary bg-accent" : "border-input",
        className,
      )}
    >
      <UploadIcon className="size-6 text-primary" />
      <h2 className="mt-3 text-lg font-semibold">{over ? "Drop it to scan" : "Check a price"}</h2>
      <p className="mt-1 max-w-[34ch] text-sm text-balance text-muted-foreground">
        Drop or paste a product photo, a screenshot of a listing, or a shop&rsquo;s PDF quotation.
      </p>
      <Button className="mt-4" disabled={running} onClick={() => input.current?.click()}>
        Choose a file
      </Button>
      <p className="mt-3 text-xs text-muted-foreground">JPG, PNG, HEIC or PDF, up to 15 MB</p>
      <input
        ref={input}
        type="file"
        accept={ACCEPTED}
        className="hidden"
        aria-label="File to scan"
        onChange={(event) => {
          const chosen = event.target.files?.[0];
          if (chosen) void start(chosen);
          event.target.value = "";
        }}
      />
    </div>
  );
}
