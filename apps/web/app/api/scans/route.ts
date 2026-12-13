import { NextResponse } from "next/server";
import { startScan } from "@/lib/api/client";
import { sessionToken } from "@/lib/session";

/** Forwards an upload, attaching the token the browser cannot read. */
export async function POST(request: Request): Promise<NextResponse> {
  const token = await sessionToken();
  if (!token) {
    return NextResponse.json({ error: "Sign in to scan something" }, { status: 401 });
  }

  const form = await request.formData();
  const file = form.get("file");

  if (!(file instanceof File)) {
    return NextResponse.json({ error: "Choose a photo or PDF first" }, { status: 400 });
  }

  const result = await startScan(token, file);

  if (!result.ok) {
    return NextResponse.json(
      { error: result.error.message, kind: result.error.kind },
      { status: result.error.kind === "quota" ? 429 : 400 },
    );
  }

  return NextResponse.json(result.value, { status: 202 });
}
