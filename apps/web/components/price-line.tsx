"use client";

import { useEffect, useRef, useState } from "react";
import type { PricedRow } from "@/lib/api/client";
import { npr } from "@/lib/format";
import { priceScale, priceTicks, stackDots } from "@/lib/price-line";
import { cn } from "@/lib/utils";

/**
 * Every seller as a dot on one line of prices, with the typical price and the
 * user's own quotation marked across it.
 *
 * A dot per seller rather than a bar: sellers of one product ask similar
 * prices, so bars from zero come out nearly the same length, while on a line
 * the clusters and the stragglers are plain to see.
 *
 * One dot is always selected. Pointing at a dot, or moving with the arrow
 * keys, selects it, and the page shows that seller's details; nothing depends
 * on hovering, so it works the same by touch and by keyboard.
 */

const DOT = 14;
const LEVEL = 17;

export function PriceLine({
  rows,
  medianNpr,
  quote,
  activeId,
  onSelect,
}: {
  /** Comparable sellers only, cheapest first. */
  rows: PricedRow[];
  medianNpr: number | null;
  quote: number | null;
  activeId: string | null;
  onSelect: (id: string) => void;
}) {
  const plot = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);

  useEffect(() => {
    const element = plot.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const scale = priceScale(rows.map((row) => row.landedNpr), quote);
  const positions = rows.map((row) => scale.at(row.landedNpr));
  const levels = stackDots(positions, ((DOT + 2) / width) * 100);
  const height = Math.max(Math.max(...levels) + 1, 3) * LEVEL + 8;
  const ticks = priceTicks(scale, width < 480 ? 3 : 5);
  const selected = Math.max(0, rows.findIndex((row) => row.id === activeId));

  /** The dot nearest the pointer, so nobody has to land on one exactly. */
  function nearest(event: React.PointerEvent<HTMLDivElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const x = event.clientX - box.left;
    const fromBase = box.bottom - event.clientY;
    let best = 0;
    let bestDistance = Number.POSITIVE_INFINITY;
    positions.forEach((position, index) => {
      const dx = (position / 100) * box.width - x;
      const dy = levels[index] * LEVEL + LEVEL / 2 - fromBase;
      const distance = Math.hypot(dx, dy);
      if (distance < bestDistance) {
        best = index;
        bestDistance = distance;
      }
    });
    if (bestDistance <= 28) onSelect(rows[best].id);
  }

  function move(event: React.KeyboardEvent) {
    const last = rows.length - 1;
    const next = {
      ArrowRight: Math.min(selected + 1, last),
      ArrowLeft: Math.max(selected - 1, 0),
      Home: 0,
      End: last,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    onSelect(rows[next].id);
    plot.current?.querySelectorAll<HTMLElement>("[data-dot]")[next]?.focus();
  }

  return (
    <div className="pt-16 text-xs">
      <div
        ref={plot}
        role="radiogroup"
        aria-label="Sellers by price, cheapest first"
        className="relative border-b border-panel-line"
        style={{ height }}
        onPointerMove={nearest}
        onPointerDown={nearest}
        onKeyDown={move}
      >
        {quote !== null && (
          <Marker at={scale.at(quote)} lift={48} className="border-panel-quote border-l-2">
            <span className="rounded-sm bg-panel-quote px-1.5 py-0.5 font-semibold text-black">
              Your quote{(quote < scale.min || quote > scale.max) && ", off the scale"}
            </span>
          </Marker>
        )}
        {medianNpr !== null && rows.length > 1 && (
          <Marker at={scale.at(medianNpr)} lift={22} className="border-dashed border-panel-muted border-l-[1.5px]">
            <span className="figures bg-panel px-1 text-panel-muted">Typical {npr(medianNpr)}</span>
          </Marker>
        )}

        {rows.map((row, index) => {
          const best = row.deltaVsBestNpr === 0;
          const active = index === selected;
          return (
            <button
              key={row.id}
              type="button"
              role="radio"
              data-dot
              aria-checked={active}
              aria-label={`${row.store || "Unknown seller"}, ${npr(row.landedNpr)}${best ? ", cheapest" : ""}`}
              tabIndex={active ? 0 : -1}
              onFocus={() => onSelect(row.id)}
              onClick={() => onSelect(row.id)}
              className={cn(
                "absolute -translate-x-1/2 rounded-full ring-2 ring-panel transition-transform outline-none",
                "before:absolute before:-inset-1.5 focus-visible:outline-2 focus-visible:outline-offset-3 focus-visible:outline-panel-foreground",
                best ? "bg-panel-best" : "bg-panel-seller",
                active && "z-10 scale-125 ring-panel-foreground",
              )}
              style={{
                left: `${positions[index]}%`,
                bottom: levels[index] * LEVEL + 4,
                width: DOT,
                height: DOT,
              }}
            />
          );
        })}
      </div>

      <div className="figures relative h-6 text-panel-muted" aria-hidden>
        {ticks.map((tick) => (
          <span
            key={tick}
            className="absolute top-2 -translate-x-1/2 whitespace-nowrap"
            style={{ left: `clamp(1.75rem, ${scale.at(tick)}%, calc(100% - 1.75rem))` }}
          >
            {npr(tick)}
          </span>
        ))}
      </div>
    </div>
  );
}

/** A line down to the axis with its name on top, kept inside the plot at either end. */
function Marker({
  at,
  lift,
  className,
  children,
}: {
  at: number;
  /** How far above the dots the name sits, so two markers never share a row. */
  lift: number;
  className: string;
  children: React.ReactNode;
}) {
  return (
    <div
      className="pointer-events-none absolute bottom-0 transition-[left] duration-300"
      style={{ left: `${at}%`, top: -lift }}
    >
      <div className={cn("absolute inset-y-0 left-0 -translate-x-1/2", className)} />
      <div
        className={cn(
          "absolute top-0 whitespace-nowrap",
          at < 12 ? "-translate-x-1" : at > 88 ? "-translate-x-[calc(100%-4px)]" : "-translate-x-1/2",
        )}
      >
        {children}
      </div>
    </div>
  );
}
