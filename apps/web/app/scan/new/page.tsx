"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

/**
 * Starting a scan.
 *
 * The page is a single question -- what is this? -- so it is a single target.
 * The stages below it are shown before anything is uploaded rather than
 * appearing one by one, because a scan takes the better part of a minute and
 * somebody watching a blank screen does not know whether it is working. Seven
 * named steps say what is happening and roughly how much is left.
 */

const STAGES = [
  { stage: "Read the file", detail: "Rotate, resize, fingerprint" },
  { stage: "Identify the product", detail: "One vision model call" },
  { stage: "Read the text on it", detail: "Model numbers, prices, barcodes" },
  { stage: "Describe what to look for", detail: "Brand, model, configuration" },
  { stage: "Search Nepali sellers", detail: "Marketplaces and retailers" },
  { stage: "Check they are the same product", detail: "Identifiers, then titles" },
  { stage: "Compare and explain", detail: "Spread, drivers, best deal" },
] as const;

export default function NewScan() {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [running, setRunning] = useState(false);
  const [reached, setReached] = useState(-1);

  function start() {
    if (running) return;
    setRunning(true);

    // Stands in for the SSE stream until the API has routes. The cadence is
    // roughly what the real stages cost: the vision call and the search are
    // the slow ones.
    const pace = [500, 2600, 1400, 700, 3400, 900, 2200];
    let step = 0;

    const next = () => {
      setReached(step);
      if (step === STAGES.length - 1) {
        setTimeout(() => router.push("/scan/vostro-3520"), 600);
        return;
      }
      const wait = pace[step];
      step += 1;
      setTimeout(next, wait);
    };

    next();
  }

  return (
    <>
      <header className="mt-10">
        <h1 className="text-2xl font-extrabold">What is this?</h1>
        <p className="mt-2 max-w-[56ch] text-ink-soft">
          A photo of the product, a screenshot of a listing, or a shop quotation as a PDF.
          You do not need to know the model name — that is the part we work out.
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
          start();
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
        onChange={start}
      />

      <ol className="mt-12">
        {STAGES.map((item, index) => {
          const done = index < reached;
          const active = index === reached;

          return (
            <li
              key={item.stage}
              className={`flex items-baseline gap-4 border-b border-rule py-3 ${
                running && !done && !active ? "opacity-40" : ""
              }`}
            >
              <span
                className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${
                  done ? "bg-verdigris" : active ? "bg-brass" : "bg-rule"
                }`}
              />
              <span className={`flex-1 ${active ? "font-semibold" : ""}`}>{item.stage}</span>
              <span className="text-sm text-ink-faint">{item.detail}</span>
            </li>
          );
        })}
      </ol>

      <p className="mt-6 max-w-[60ch] text-sm text-ink-faint">
        Scanning the same thing twice costs nothing — the second one is answered from the
        first.
      </p>
    </>
  );
}
