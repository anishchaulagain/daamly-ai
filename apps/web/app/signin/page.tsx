"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

/**
 * Signing in, or signing up, on one screen.
 *
 * Two forms would mean guessing which one somebody wants and being wrong
 * about half the time. The same two fields answer both questions, so the
 * only thing that changes is which button they press.
 */
export default function SignIn() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(mode: "login" | "register") {
    setBusy(true);
    setError(null);

    const response = await fetch("/api/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password, mode }),
    });

    if (!response.ok) {
      const body = (await response.json()) as { error?: string };
      setError(body.error ?? "That did not work. Try again.");
      setBusy(false);
      return;
    }

    router.push("/");
    router.refresh();
  }

  return (
    <div className="mx-auto mt-16 max-w-sm">
      <h1 className="text-2xl font-extrabold">भाउ कति?</h1>
      <p className="mt-2 text-ink-soft">
        Sign in to scan a product and see what it should cost.
      </p>

      <form
        className="mt-8"
        onSubmit={(event) => {
          event.preventDefault();
          void submit("login");
        }}
      >
        <label className="block">
          <span className="text-sm text-ink-soft">Email</span>
          <input
            type="email"
            required
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            className="mt-1 w-full border-b border-rule bg-transparent py-2 focus:border-brass focus:outline-none"
          />
        </label>

        <label className="mt-6 block">
          <span className="text-sm text-ink-soft">Password</span>
          <input
            type="password"
            required
            minLength={10}
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            className="mt-1 w-full border-b border-rule bg-transparent py-2 focus:border-brass focus:outline-none"
          />
          <span className="mt-1 block text-xs text-ink-faint">
            Ten characters or more. Length is what makes it hard to guess.
          </span>
        </label>

        {error && (
          <p role="alert" className="mt-5 border-l-2 border-rust pl-3 text-sm text-rust">
            {error}
          </p>
        )}

        <div className="mt-8 flex items-center gap-4">
          <button
            type="submit"
            disabled={busy}
            className="bg-verdigris px-5 py-2.5 text-paper disabled:opacity-60"
          >
            {busy ? "Signing in" : "Sign in"}
          </button>

          <button
            type="button"
            disabled={busy}
            onClick={() => void submit("register")}
            className="border-b border-rule pb-0.5 text-sm text-ink-soft hover:border-brass hover:text-ink disabled:opacity-60"
          >
            Create an account
          </button>
        </div>
      </form>
    </div>
  );
}
