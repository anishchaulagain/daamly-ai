import { Skeleton } from "@/components/ui/skeleton";

/** Holds the shape of a page while its prices load, so nothing jumps after. */
export default function Loading() {
  return (
    <div className="flex w-full max-w-7xl flex-col gap-6 p-4 pt-18 lg:p-8 lg:pt-20" role="status">
      <span className="sr-only">Loading</span>
      <Skeleton className="h-96 rounded-xl" />
      <Skeleton className="h-64 rounded-xl" />
    </div>
  );
}
