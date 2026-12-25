import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const STATES = {
  complete: { label: "Ready", dot: "bg-success" },
  running: { label: "Scanning", dot: "bg-warning animate-pulse" },
  pending: { label: "Queued", dot: "bg-muted-foreground" },
  failed: { label: "Failed", dot: "bg-destructive" },
} as const;

type State = keyof typeof STATES;

function stateOf(status: string): State {
  return status in STATES ? (status as State) : "pending";
}

/** A scan's state: green ready, amber scanning, red failed. */
export function ScanStatus({ status, dotOnly = false }: { status: string; dotOnly?: boolean }) {
  const state = STATES[stateOf(status)];
  const dot = <span aria-hidden className={cn("size-2 shrink-0 rounded-full", state.dot)} />;

  if (dotOnly) {
    return (
      <span className="flex size-4 shrink-0 items-center justify-center" title={state.label}>
        {dot}
      </span>
    );
  }

  return (
    <Badge variant="outline" className="gap-1.5 px-2 font-normal text-muted-foreground">
      {dot}
      {state.label}
    </Badge>
  );
}
