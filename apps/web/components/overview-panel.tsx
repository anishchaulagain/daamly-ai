"use client";

import { ChevronDownIcon } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";
import { PricePanel } from "@/components/price-panel";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { Scan, ScanSummary } from "@/lib/api/client";
import { npr } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * The price panel on the overview, with a menu to put another scan in it.
 *
 * The choice lives in the address, so it survives a reload and can be
 * bookmarked. While the next one loads, the current one stays, dimmed.
 */
export function OverviewPanel({
  scan,
  choices,
  className,
}: {
  scan: Scan;
  choices: ScanSummary[];
  className?: string;
}) {
  const router = useRouter();
  const [loading, load] = useTransition();
  const [activeId, setActiveId] = useState<string | null>(null);

  return (
    <PricePanel
      key={scan.id}
      scan={scan}
      activeId={activeId}
      onSelect={setActiveId}
      className={cn("transition-opacity", loading && "opacity-60", className)}
      title={
        choices.length > 1 ? (
          <DropdownMenu>
            <DropdownMenuTrigger className="-ml-2 flex max-w-full items-center gap-1.5 rounded-md px-2 py-0.5 text-left outline-none hover:bg-panel-raised focus-visible:ring-2 focus-visible:ring-panel-foreground">
              <span className="truncate">{scan.product}</span>
              <ChevronDownIcon className="size-4 shrink-0" />
              <span className="sr-only">Show another scan</span>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="w-80 max-w-[calc(100vw-2rem)]">
              <DropdownMenuRadioGroup
                value={scan.id}
                onValueChange={(id) => load(() => router.push(`/?scan=${id}`, { scroll: false }))}
              >
                {choices.map((choice) => (
                  <DropdownMenuRadioItem key={choice.id} value={choice.id} className="gap-3">
                    <span className="min-w-0 flex-1 truncate">{choice.product}</span>
                    <span className="figures text-muted-foreground">
                      {choice.summary.medianNpr !== null && npr(choice.summary.medianNpr)}
                    </span>
                  </DropdownMenuRadioItem>
                ))}
              </DropdownMenuRadioGroup>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : (
          <span className="block truncate">{scan.product}</span>
        )
      }
      actions={
        <Link
          href={`/scan/${scan.id}`}
          className="shrink-0 rounded-md text-sm underline decoration-panel-muted underline-offset-4 outline-none hover:decoration-panel-foreground focus-visible:ring-2 focus-visible:ring-panel-foreground"
        >
          Full comparison
        </Link>
      }
    />
  );
}
