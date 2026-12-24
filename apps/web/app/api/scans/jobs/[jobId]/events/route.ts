import { API_URL } from "@/lib/api/client";
import { sessionToken } from "@/lib/session";

/**
 * Passes the progress stream through, attaching the token.
 *
 * The body is piped rather than read: buffering it here would collect the
 * whole stream and deliver it when the scan had already finished, which is
 * the one thing a progress stream must not do.
 *
 * `Last-Event-ID` is passed on, so a browser reconnecting after a dropped
 * connection is sent only what it missed.
 */
export async function GET(
  request: Request,
  { params }: { params: Promise<{ jobId: string }> },
): Promise<Response> {
  const token = await sessionToken();
  if (!token) return new Response("Sign in to continue", { status: 401 });

  const { jobId } = await params;

  const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
  const lastEventId = request.headers.get("last-event-id");
  if (lastEventId) headers["Last-Event-ID"] = lastEventId;

  let upstream: Response;
  try {
    upstream = await fetch(`${API_URL}/scans/jobs/${jobId}/events`, {
      headers,
      cache: "no-store",
    });
  } catch {
    // The API is unreachable, perhaps restarting. 502 tells the browser to
    // try again rather than give up.
    return new Response("Could not reach the API", { status: 502 });
  }

  if (!upstream.ok || !upstream.body) {
    return new Response("Could not follow that scan", { status: upstream.status || 502 });
  }

  return new Response(upstream.body, {
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache, no-transform",
      "X-Accel-Buffering": "no",
    },
  });
}
