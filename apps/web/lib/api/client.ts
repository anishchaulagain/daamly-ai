/**
 * Talking to the API.
 *
 * Every shape here comes from `schema.d.ts`, which is generated from the
 * API's own OpenAPI document. Nothing in this file describes a response —
 * it only names one. That is the point: the previous version of `types.ts`
 * mirrored the Python models by hand, and a field renamed on the server
 * would have gone on type-checking perfectly here while returning undefined
 * at runtime.
 *
 * Errors are values, not exceptions. A failed scan, an expired session and a
 * spent allowance are all ordinary outcomes the dashboard has something
 * specific to say about, and wrapping them in a thrown error pushes every
 * caller into a try/catch that then has to re-derive which one it was.
 */

import type { components, paths } from "./schema";

type Schemas = components["schemas"];

export type Scan = Schemas["ScanResponse"];
export type ScanSummary = Schemas["ScanSummaryResponse"];
export type PricedRow = Schemas["RowResponse"];
export type PriceSummary = Schemas["SummaryResponse"];
export type Verdict = Schemas["VerdictResponse"];
export type Driver = Schemas["DriverResponse"];
export type Allowance = Schemas["AllowanceResponse"];
export type Session = Schemas["SessionResponse"];
export type Job = Schemas["JobResponse"];
export type Me = Schemas["MeResponse"];
export type Usage = Schemas["UsageResponse"];
export type UsageGroup = Schemas["UsageGroupResponse"];
export type UsageFailure = Schemas["UsageFailureResponse"];

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/** What went wrong, in terms the interface can act on. */
export type Failure =
  | { kind: "unauthorized"; message: string }
  | { kind: "not-found"; message: string }
  | { kind: "quota"; message: string }
  | { kind: "too-large"; message: string }
  | { kind: "offline"; message: string }
  | { kind: "server"; message: string };

export type Result<T> = { ok: true; value: T } | { ok: false; error: Failure };

function failure(status: number, message: string): Failure {
  // Each of these has a different thing for the interface to say, which is
  // why they are separate kinds rather than a status code the caller
  // re-interprets.
  if (status === 401) return { kind: "unauthorized", message };
  if (status === 404) return { kind: "not-found", message };
  if (status === 429) return { kind: "quota", message };
  if (status === 413) return { kind: "too-large", message };
  return { kind: "server", message };
}

async function request<T>(
  path: string,
  { token, ...init }: RequestInit & { token?: string } = {},
): Promise<Result<T>> {
  let response: Response;

  try {
    response = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...init.headers,
      },
      cache: "no-store",
    });
  } catch {
    // A rejected fetch is the network, not the API. Saying "server error"
    // here would send someone looking at logs for a request that never
    // arrived.
    return {
      ok: false,
      error: { kind: "offline", message: "Could not reach Daamly. Check your connection." },
    };
  }

  if (!response.ok) {
    return { ok: false, error: failure(response.status, await readDetail(response)) };
  }

  if (response.status === 204) {
    return { ok: true, value: undefined as T };
  }

  return { ok: true, value: (await response.json()) as T };
}

/**
 * The server's own wording, when it has any.
 *
 * FastAPI puts a sentence in `detail` and those sentences are written for
 * people — "You have used 50 of 50 model requests today" is better than
 * anything this layer could invent from a status code.
 */
async function readDetail(response: Response): Promise<string> {
  try {
    const body = await response.json();
    const detail = (body as { detail?: unknown }).detail;

    if (typeof detail === "string") return detail;

    // 422 from pydantic is an array of per-field problems.
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: string };
      if (typeof first.msg === "string") return first.msg;
    }
  } catch {
    // Falls through to the generic message below.
  }

  return "Something went wrong. Try again.";
}

// --- auth ------------------------------------------------------------------

type RegisterBody = paths["/auth/register"]["post"]["requestBody"]["content"]["application/json"];
type LoginBody = paths["/auth/login"]["post"]["requestBody"]["content"]["application/json"];

/**
 * Sign-in and sign-up are rate limited per client address. These calls come
 * from the dashboard's server, so the browser's address is passed on, or
 * every visitor would share one limit. The API believes it only from a
 * trusted proxy (BHAU_TRUSTED_PROXIES).
 */
function authHeaders(forwardedFor: string | null): HeadersInit {
  return {
    "Content-Type": "application/json",
    ...(forwardedFor ? { "X-Forwarded-For": forwardedFor } : {}),
  };
}

export function register(
  body: RegisterBody,
  forwardedFor: string | null = null,
): Promise<Result<Session>> {
  return request<Session>("/auth/register", {
    method: "POST",
    headers: authHeaders(forwardedFor),
    body: JSON.stringify(body),
  });
}

export function login(body: LoginBody, forwardedFor: string | null = null): Promise<Result<Session>> {
  return request<Session>("/auth/login", {
    method: "POST",
    headers: authHeaders(forwardedFor),
    body: JSON.stringify(body),
  });
}

export function logout(token: string): Promise<Result<void>> {
  return request<void>("/auth/logout", { method: "POST", token });
}

// --- scans -----------------------------------------------------------------

export function listScans(token: string): Promise<Result<ScanSummary[]>> {
  return request<ScanSummary[]>("/scans", { token });
}

export function getScan(token: string, id: string): Promise<Result<Scan>> {
  return request<Scan>(`/scans/${id}`, { token });
}

export function getMe(token: string): Promise<Result<Me>> {
  return request<Me>("/me", { token });
}

export function getAllowance(token: string): Promise<Result<Allowance>> {
  return request<Allowance>("/me/allowance", { token });
}

/** What the signed-in user's model calls cost over the last `days` days. */
export function getUsage(token: string, days: number): Promise<Result<Usage>> {
  return request<Usage>(`/me/usage?days=${days}`, { token });
}

export function startScan(token: string, file: File): Promise<Result<Job>> {
  const form = new FormData();
  form.append("file", file);

  // No Content-Type header: the browser has to set it, because only the
  // browser knows the multipart boundary it generated.
  return request<Job>("/scans", { method: "POST", token, body: form });
}

/** Try a scan that stopped early again, from the original the API kept. */
export function retryScan(token: string, id: string): Promise<Result<Job>> {
  return request<Job>(`/scans/${encodeURIComponent(id)}/retry`, { method: "POST", token });
}

// --- progress --------------------------------------------------------------

export type StageEvent = {
  stage: string;
  status: string;
  detail: string;
};

export type ScanProgress =
  | { kind: "stage"; event: StageEvent }
  | { kind: "done"; scanId: string; cached: boolean }
  | { kind: "failed"; reason: string };

/**
 * Watch a scan.
 *
 * `EventSource` cannot send an Authorization header, so the stream is read
 * with `fetch` and parsed here. That is a dozen lines against moving session
 * tokens into a query string, where they would land in every access log the
 * request passes through.
 *
 * `url` is absolute so this serves both callers: the browser points it at the
 * app's own proxy route, which holds the token in a cookie it cannot read;
 * anything server-side points it at the API and passes the token.
 *
 * A dropped connection is picked up again, with the id of the last event as
 * `Last-Event-ID`, so only what was missed is sent. That covers a phone
 * changing networks and, when scans run on the worker, an API restart: the
 * scan carries on regardless and its progress is waiting in Redis.
 *
 * Returns a function that stops watching. Calling it is not optional: a scan
 * page left open holds the connection until the scan ends otherwise.
 */
export function watchScan(
  url: string,
  onProgress: (progress: ScanProgress) => void,
  token?: string,
): () => void {
  const controller = new AbortController();

  void (async () => {
    let lastId: string | null = null;
    let failures = 0;

    while (!controller.signal.aborted) {
      if (failures > 0) {
        if (failures > RECONNECT_ATTEMPTS) {
          onProgress({ kind: "failed", reason: "Lost the connection while scanning." });
          return;
        }
        await pause(Math.min(1000 * 2 ** (failures - 1), 8000), controller.signal);
        if (controller.signal.aborted) return;
      }

      const headers: Record<string, string> = {};
      if (token) headers.Authorization = `Bearer ${token}`;
      if (lastId) headers["Last-Event-ID"] = lastId;

      let response: Response;
      try {
        response = await fetch(url, { headers, signal: controller.signal, cache: "no-store" });
      } catch {
        failures += 1;
        continue;
      }

      if (!response.ok || !response.body) {
        // A server error is worth another try (an API restarting answers
        // 502 or 503 for a moment); anything else will not change.
        if (response.status >= 500) {
          failures += 1;
          continue;
        }
        onProgress({
          kind: "failed",
          reason: lastId
            ? "Lost track of the scan. Open it from your scans to see how it ended."
            : "Could not follow the scan.",
        });
        return;
      }

      const outcome = await follow(response.body, controller.signal, (id, progress) => {
        if (id) lastId = id;
        failures = 0;
        if (progress) onProgress(progress);
      });

      if (outcome === "finished" || controller.signal.aborted) return;
      failures += 1;
    }
  })();

  return () => controller.abort();
}

// Enough to ride out a network change or an API restart, not so many that a
// scan page keeps trying for minutes after the service has gone.
const RECONNECT_ATTEMPTS = 5;

function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      resolve();
    });
  });
}

/**
 * Read one connection's events until the scan ends or the connection does.
 */
async function follow(
  body: ReadableStream<Uint8Array>,
  signal: AbortSignal,
  onEvent: (id: string | null, progress: ScanProgress | null) => void,
): Promise<"finished" | "dropped"> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return "dropped";

      buffer += decoder.decode(value, { stream: true });

      // Events are separated by a blank line. A chunk can split one in
      // half, so only whole events are taken and the remainder stays in
      // the buffer.
      let boundary = buffer.indexOf("\n\n");
      while (boundary !== -1) {
        const raw = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const { id, progress } = parseEvent(raw);
        onEvent(id, progress);
        if (progress && progress.kind !== "stage") return "finished";
        boundary = buffer.indexOf("\n\n");
      }
    }
  } catch {
    // An aborted read is the caller unsubscribing, not a failure.
    return signal.aborted ? "finished" : "dropped";
  }
}

function parseEvent(raw: string): { id: string | null; progress: ScanProgress | null } {
  // Heartbeats are comment lines and carry nothing.
  if (raw.startsWith(":")) return { id: null, progress: null };

  let id: string | null = null;
  let name = "";
  let data = "";

  for (const line of raw.split("\n")) {
    if (line.startsWith("id:")) id = line.slice(3).trim();
    else if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }

  return { id, progress: toProgress(name, data) };
}

function toProgress(name: string, data: string): ScanProgress | null {
  if (!name || !data) return null;

  let payload: Record<string, unknown>;
  try {
    payload = JSON.parse(data) as Record<string, unknown>;
  } catch {
    return null;
  }

  if (name === "stage") {
    return {
      kind: "stage",
      event: {
        stage: String(payload.stage ?? ""),
        status: String(payload.status ?? ""),
        detail: String(payload.detail ?? ""),
      },
    };
  }

  if (name === "done") {
    return {
      kind: "done",
      scanId: String(payload.scan ?? ""),
      cached: Boolean(payload.cached),
    };
  }

  if (name === "failed") {
    return { kind: "failed", reason: String(payload.reason ?? "The scan failed.") };
  }

  return null;
}
