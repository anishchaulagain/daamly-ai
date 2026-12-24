import { NextResponse } from "next/server";
import { retryScan } from "@/lib/api/client";
import { sessionToken } from "@/lib/session";

/** Starts a retry of a scan that stopped early, attaching the token. */
export async function POST(
  _request: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const token = await sessionToken();
  if (!token) {
    return NextResponse.json({ error: "Sign in to continue" }, { status: 401 });
  }

  const { id } = await params;
  const result = await retryScan(token, id);

  if (!result.ok) {
    const status = result.error.kind === "quota" ? 429 : result.error.kind === "not-found" ? 404 : 409;
    return NextResponse.json({ error: result.error.message }, { status });
  }

  return NextResponse.json(result.value, { status: 202 });
}
