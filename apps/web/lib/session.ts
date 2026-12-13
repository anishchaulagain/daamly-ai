import "server-only";

import { cookies } from "next/headers";

/**
 * Where the session token lives.
 *
 * In an httpOnly cookie, which means no script on the page can read it. The
 * obvious alternative — `localStorage` — is readable by anything that
 * executes in the page, so a single injected script walks away with a
 * thirty-day session. The API hands back a bearer token; keeping it on this
 * side of the app and attaching it here is what stops it reaching the
 * browser at all.
 *
 * The cost is real and worth stating: every API call now goes through this
 * app rather than straight to the API, including the progress stream. Three
 * route handlers do that forwarding, and they exist for no other reason.
 */

const COOKIE = "bhau_session";

/** The token for the current request, or null if nobody is signed in. */
export async function sessionToken(): Promise<string | null> {
  const store = await cookies();
  return store.get(COOKIE)?.value ?? null;
}

export async function setSessionCookie(token: string, expiresAt: string): Promise<void> {
  const store = await cookies();

  store.set(COOKIE, token, {
    httpOnly: true,
    // Off in development because the dev server is plain HTTP; a cookie
    // marked secure there is simply never stored and sign-in appears to do
    // nothing at all.
    secure: process.env.NODE_ENV === "production",
    // Lax rather than strict: strict drops the cookie on any navigation that
    // arrives from another site, so following a link to a scan would show a
    // signed-in user the sign-in page.
    sameSite: "lax",
    path: "/",
    expires: new Date(expiresAt),
  });
}

export async function clearSessionCookie(): Promise<void> {
  const store = await cookies();
  store.delete(COOKIE);
}
