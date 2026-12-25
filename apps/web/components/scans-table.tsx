"use client";

import {
  FlexRender,
  columnFilteringFeature,
  createColumnHelper,
  createFilteredRowModel,
  createPaginatedRowModel,
  createSortedRowModel,
  filterFns,
  globalFilteringFeature,
  rowPaginationFeature,
  rowSortingFeature,
  sortFns,
  tableFeatures,
  useTable,
} from "@tanstack/react-table";
import { ArrowDownIcon, ArrowUpDownIcon, ArrowUpIcon, ChevronLeftIcon, ChevronRightIcon, SearchIcon } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { ScanStatus } from "@/components/scan-status";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { ScanSummary } from "@/lib/api/client";
import { ago, npr, percent } from "@/lib/format";

/**
 * Scan history as a data table: narrow by outcome, search, sort, page. A
 * whole row opens its scan.
 *
 * On TanStack Table v9's own API rather than its v8 compatibility shim -- a dashboard meant to
 * last should not start life on the deprecated path.
 */

const features = tableFeatures({
  rowSortingFeature,
  // Global filtering is built on column filtering in v9 and refuses to
  // compile without it.
  columnFilteringFeature,
  globalFilteringFeature,
  rowPaginationFeature,
  sortedRowModel: createSortedRowModel(),
  filteredRowModel: createFilteredRowModel(),
  paginatedRowModel: createPaginatedRowModel(),
  sortFns,
  filterFns,
});

const column = createColumnHelper<typeof features, ScanSummary>();

const columns = column.columns([
  column.accessor("product", {
    header: "Product",
    cell: ({ row }) => (
      <Link
        href={`/scan/${row.original.id}`}
        className="flex min-w-0 items-center gap-2.5 font-medium outline-none after:absolute after:inset-0 focus-visible:underline"
      >
        <ScanStatus status={row.original.status} dotOnly />
        <span className="truncate">{row.original.product}</span>
      </Link>
    ),
  }),
  column.accessor((scan) => scan.summary.lowNpr ?? Number.POSITIVE_INFINITY, {
    id: "best",
    header: "Cheapest",
    cell: ({ row }) => {
      const { summary, status } = row.original;
      if (summary.lowNpr !== null) return <span className="figures font-medium">{npr(summary.lowNpr)}</span>;
      return (
        <span className="text-muted-foreground">
          {status === "failed" ? "Stopped early" : status === "complete" ? "No prices" : "Scanning"}
        </span>
      );
    },
  }),
  column.accessor((scan) => scan.summary.medianNpr ?? Number.POSITIVE_INFINITY, {
    id: "typical",
    header: "Typical",
    cell: ({ row }) =>
      row.original.summary.medianNpr === null ? (
        <span className="text-muted-foreground">—</span>
      ) : (
        <span className="figures">{npr(row.original.summary.medianNpr)}</span>
      ),
  }),
  column.accessor((scan) => scan.summary.spreadPct ?? -1, {
    id: "spread",
    header: "Spread",
    cell: ({ row }) =>
      row.original.summary.spreadPct === null ? (
        <span className="text-muted-foreground">—</span>
      ) : (
        <span className="figures">{percent(row.original.summary.spreadPct)}</span>
      ),
  }),
  column.accessor((scan) => scan.summary.count, {
    id: "sellers",
    header: "Sellers",
    cell: ({ getValue }) => <span className="figures">{getValue()}</span>,
  }),
  column.accessor("observedAt", {
    header: "Scanned",
    cell: ({ getValue }) => <span className="text-muted-foreground">{ago(getValue())}</span>,
  }),
]);

const OUTCOMES = {
  all: { label: "All", keep: () => true },
  priced: { label: "With prices", keep: (scan: ScanSummary) => scan.summary.count > 0 },
  failed: { label: "Stopped early", keep: (scan: ScanSummary) => scan.status === "failed" },
} as const;

type Outcome = keyof typeof OUTCOMES;

/** Columns that give way on narrow screens, least needed first. */
const HIDDEN: Record<string, string> = {
  sellers: "hidden lg:table-cell",
  spread: "hidden lg:table-cell",
  typical: "hidden md:table-cell",
  observedAt: "hidden sm:table-cell",
};

export function ScansTable({ data }: { data: ScanSummary[] }) {
  const [outcome, setOutcome] = useState<Outcome>("all");
  const shown = useMemo(() => data.filter(OUTCOMES[outcome].keep), [data, outcome]);
  const table = useTable(
    {
      features,
      columns,
      data: shown,
      initialState: {
        sorting: [{ id: "observedAt", desc: true }],
        pagination: { pageIndex: 0, pageSize: 8 },
      },
      globalFilterFn: "includesString",
    },
    (state) => state,
  );

  const rows = table.getRowModel().rows;
  const filter = String(table.state.globalFilter ?? "");

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="group" aria-label="Which scans to show" className="flex rounded-lg bg-muted p-[3px]">
          {(Object.keys(OUTCOMES) as Outcome[]).map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={key === outcome}
              onClick={() => setOutcome(key)}
              className="h-7 rounded-md px-2.5 text-sm font-medium text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 aria-pressed:bg-background aria-pressed:text-foreground aria-pressed:shadow-sm dark:aria-pressed:bg-input/50"
            >
              {OUTCOMES[key].label}
            </button>
          ))}
        </div>
        <div className="relative w-full sm:w-64">
          <SearchIcon className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            placeholder="Search by product"
            aria-label="Search scans by product"
            value={filter}
            onChange={(event) => table.setGlobalFilter(event.target.value)}
            className="h-8 pl-8"
          />
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border">
        <Table>
          <TableHeader className="bg-muted/50">
            {table.getHeaderGroups().map((group) => (
              <TableRow key={group.id}>
                {group.headers.map((header) => {
                  const sorted = header.column.getIsSorted();
                  const numeric = header.column.id !== "product";
                  return (
                    <TableHead
                      key={header.id}
                      className={`last:pr-4 ${numeric ? "text-right" : "pl-4"} ${HIDDEN[header.column.id] ?? ""}`}
                    >
                      <button
                        type="button"
                        onClick={header.column.getToggleSortingHandler()}
                        className={`inline-flex items-center gap-1 align-middle hover:text-foreground ${numeric ? "flex-row-reverse" : ""}`}
                      >
                        <FlexRender header={header} />
                        {sorted === "asc" ? (
                          <ArrowUpIcon className="size-3.5" />
                        ) : sorted === "desc" ? (
                          <ArrowDownIcon className="size-3.5" />
                        ) : (
                          <ArrowUpDownIcon className="size-3.5 opacity-40" />
                        )}
                      </button>
                    </TableHead>
                  );
                })}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {rows.length > 0 ? (
              rows.map((row) => (
                <TableRow key={row.id} className="relative cursor-pointer">
                  {row.getAllCells().map((cell) => (
                    <TableCell
                      key={cell.id}
                      className={`${cell.column.id === "product" ? "max-w-44 py-3 pl-4 sm:max-w-80" : "text-right last:pr-4"} ${HIDDEN[cell.column.id] ?? ""}`}
                    >
                      <FlexRender cell={cell} />
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell colSpan={columns.length} className="h-24 text-center text-muted-foreground">
                  {filter ? <>No scans match &ldquo;{filter}&rdquo;.</> : "No scans here."}
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>

      <div className="flex items-center justify-between text-sm text-muted-foreground">
        <span>
          {table.getFilteredRowModel().rows.length} scan
          {table.getFilteredRowModel().rows.length === 1 ? "" : "s"}
        </span>
        <div className="flex items-center gap-2">
          <span>
            Page {table.state.pagination.pageIndex + 1} of {Math.max(table.getPageCount(), 1)}
          </span>
          <Button
            variant="outline"
            size="icon"
            className="size-8"
            onClick={() => table.previousPage()}
            disabled={!table.getCanPreviousPage()}
          >
            <ChevronLeftIcon />
            <span className="sr-only">Previous page</span>
          </Button>
          <Button
            variant="outline"
            size="icon"
            className="size-8"
            onClick={() => table.nextPage()}
            disabled={!table.getCanNextPage()}
          >
            <ChevronRightIcon />
            <span className="sr-only">Next page</span>
          </Button>
        </div>
      </div>
    </div>
  );
}
