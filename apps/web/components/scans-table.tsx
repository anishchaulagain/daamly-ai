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
import { ScanStatus } from "@/components/scan-status";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { ScanSummary } from "@/lib/api/client";
import { ago, npr, percent } from "@/lib/format";

/**
 * Scan history as a data table: search, sort, page.
 *
 * Follows the data table in shadcn's dashboard-01 block, on TanStack Table
 * v9's own API rather than its v8 compatibility shim -- a dashboard meant to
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
        className="flex min-w-0 items-center gap-2.5 font-medium hover:underline"
      >
        <ScanStatus status={row.original.status} dotOnly />
        <span className="truncate">{row.original.product}</span>
      </Link>
    ),
  }),
  column.accessor((scan) => scan.summary.lowNpr ?? Number.POSITIVE_INFINITY, {
    id: "best",
    header: "Best price",
    cell: ({ row }) => {
      const { lowNpr, highNpr } = row.original.summary;
      if (lowNpr === null || highNpr === null) return <span className="text-muted-foreground">No prices</span>;
      return (
        <span className="figures">
          {npr(lowNpr)}
          <span className="text-muted-foreground"> – {npr(highNpr)}</span>
        </span>
      );
    },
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

export function ScansTable({ data }: { data: ScanSummary[] }) {
  const table = useTable(
    {
      features,
      columns,
      data,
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
      <div className="relative max-w-xs">
        <SearchIcon className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          placeholder="Search scans"
          value={filter}
          onChange={(event) => table.setGlobalFilter(event.target.value)}
          className="h-8 pl-8"
        />
      </div>

      <div className="overflow-hidden rounded-lg border">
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
                      className={`${numeric ? "text-right" : "pl-4"} ${
                        ["sellers", "spread"].includes(header.column.id) ? "hidden md:table-cell" : header.column.id === "observedAt" ? "hidden sm:table-cell" : ""
                      }`}
                    >
                      <button
                        type="button"
                        onClick={header.column.getToggleSortingHandler()}
                        className={`inline-flex items-center gap-1 hover:text-foreground ${numeric ? "flex-row-reverse" : ""}`}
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
                <TableRow key={row.id}>
                  {row.getAllCells().map((cell) => (
                    <TableCell
                      key={cell.id}
                      className={`${cell.column.id === "product" ? "max-w-64 pl-4" : "text-right"} ${
                        ["sellers", "spread"].includes(cell.column.id) ? "hidden md:table-cell" : cell.column.id === "observedAt" ? "hidden sm:table-cell" : ""
                      }`}
                    >
                      <FlexRender cell={cell} />
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell colSpan={columns.length} className="h-24 text-center text-muted-foreground">
                  No scans match &ldquo;{filter}&rdquo;.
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
