import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { UsageFailure, UsageGroup } from "@/lib/api/client";
import { ago, compact, duration, usd } from "@/lib/format";

/** The pipeline's names for its steps, in the words the rest of the app uses. */
const STEPS: Record<string, string> = {
  vision: "Identify photo",
  reader: "Read quotation",
  verdict: "Explain prices",
};

const OUTCOMES: Record<string, string> = {
  auth_error: "Key rejected",
  unavailable: "Unavailable",
  request_error: "Request refused",
  refusal: "Model declined",
  output_error: "Unusable answer",
};

function step(stage: string): string {
  return STEPS[stage] ?? stage;
}

/**
 * One row per step and model: how often it ran, what it cost, how fast it
 * answered. p95 is the slow end a user actually waits through; p50 alone
 * would hide it.
 */
export function UsageTable({ groups }: { groups: UsageGroup[] }) {
  return (
    <div className="overflow-hidden rounded-xl border">
      <Table>
        <TableHeader className="bg-muted/50">
          <TableRow>
            <TableHead className="pl-4">Step</TableHead>
            <TableHead>Model</TableHead>
            <TableHead className="text-right">Calls</TableHead>
            <TableHead className="hidden text-right md:table-cell">Tokens in / out</TableHead>
            <TableHead className="text-right">Cost</TableHead>
            <TableHead className="hidden text-right sm:table-cell">p50</TableHead>
            <TableHead className="pr-4 text-right">p95</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {groups.map((group) => (
            <TableRow key={`${group.stage}-${group.provider}-${group.model}`}>
              <TableCell className="pl-4 font-medium">{step(group.stage)}</TableCell>
              <TableCell className="max-w-48 truncate text-muted-foreground" title={group.model}>
                {group.model}
              </TableCell>
              <TableCell className="figures text-right">
                {group.calls}
                {group.failures > 0 && (
                  <span className="text-destructive"> ({group.failures} failed)</span>
                )}
              </TableCell>
              <TableCell className="figures hidden text-right md:table-cell">
                {compact(group.inputTokens)} / {compact(group.outputTokens)}
              </TableCell>
              <TableCell className="figures text-right">
                {group.costUsd === null ? (
                  <span className="text-muted-foreground" title="No known price for this model">
                    —
                  </span>
                ) : (
                  usd(group.costUsd)
                )}
              </TableCell>
              <TableCell className="figures hidden text-right sm:table-cell">
                {duration(group.p50Ms)}
              </TableCell>
              <TableCell className="figures pr-4 text-right">{duration(group.p95Ms)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

/** The last few calls that failed, with the provider's own reason. */
export function UsageFailures({ failures }: { failures: UsageFailure[] }) {
  return (
    <div className="overflow-hidden rounded-xl border">
      <Table className="table-fixed">
        <TableHeader className="bg-muted/50">
          <TableRow>
            <TableHead className="w-32 pl-4">When</TableHead>
            <TableHead className="hidden w-36 sm:table-cell">Step</TableHead>
            <TableHead className="w-36">What happened</TableHead>
            <TableHead className="pr-4">Reason</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {failures.map((failure) => (
            <TableRow key={`${failure.at}-${failure.stage}`}>
              <TableCell className="pl-4 text-muted-foreground">{ago(failure.at)}</TableCell>
              <TableCell className="hidden sm:table-cell">{step(failure.stage)}</TableCell>
              <TableCell>
                <Badge variant="outline" className="text-destructive">
                  {OUTCOMES[failure.outcome] ?? failure.outcome}
                </Badge>
              </TableCell>
              <TableCell className="truncate pr-4 text-muted-foreground" title={failure.error ?? ""}>
                {failure.error ?? "No reason given"}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
