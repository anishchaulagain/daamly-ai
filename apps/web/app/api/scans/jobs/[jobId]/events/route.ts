import { API_URL } from "@/lib/api/client";
import { sessionToken } from "@/lib/session";

/**
 * Passes the progress stream through, attaching the token.
 *
 * The body is piped rather than read: buffering it here would collect the
 * whole stream and deliver it when the scan had already finished, which is
 * the one thing a progress stream must not do.
 */
export async function GET(
  _request: Request,
  { params }: { params: Promise<{ jobId: string }> },
): Promise<Response> {
  const token = await sessionToken();
  if (!token) return new Response("Sign in to continue", { status: 401 });

  const { jobId } = await params;

  const upstream = await fetch(`${API_URL}/scans/jobs/${jobId}/events`, {
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
  });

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
