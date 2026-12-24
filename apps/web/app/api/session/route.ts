import { NextResponse } from "next/server";
import { login, logout, register } from "@/lib/api/client";
import { clearSessionCookie, sessionToken, setSessionCookie } from "@/lib/session";

/**
 * Signing in and out.
 *
 * The browser posts credentials here rather than to the API, so the token
 * that comes back is written straight into an httpOnly cookie and never
 * reaches any script on the page.
 */

export async function POST(request: Request): Promise<NextResponse> {
  const body = (await request.json()) as {
    email: string;
    password: string;
    mode: "login" | "register";
  };

  // Next.js sets this to the browser's address (or extends the one a proxy
  // in front of it sent). Passed on so the API's limits are per visitor.
  const forwardedFor = request.headers.get("x-forwarded-for");
  const credentials = { email: body.email, password: body.password };

  const result =
    body.mode === "register"
      ? await register(credentials, forwardedFor)
      : await login(credentials, forwardedFor);

  if (!result.ok) {
    return NextResponse.json({ error: result.error.message }, { status: statusFor(result.error.kind) });
  }

  await setSessionCookie(result.value.token, result.value.expiresAt);

  // Deliberately returns nothing but success. Echoing the token back would
  // undo the entire reason it is in a cookie.
  return NextResponse.json({ ok: true });
}

export async function DELETE(): Promise<NextResponse> {
  const token = await sessionToken();

  if (token) {
    // Ends the session on the API too. Clearing only the cookie would leave
    // a token valid for thirty days in whatever logs or caches it touched.
    await logout(token);
  }

  await clearSessionCookie();
  return NextResponse.json({ ok: true });
}

function statusFor(kind: string): number {
  if (kind === "unauthorized") return 401;
  // Too many attempts. The API's sentence says how long to wait.
  if (kind === "quota") return 429;
  if (kind === "offline") return 503;
  return 400;
}
