"use client";

import { LoaderCircleIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, FieldDescription, FieldGroup, FieldLabel, FieldSeparator } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

/**
 * Adapted from shadcn/ui's login-03 block (MIT).
 *
 * One change from the block as shipped: it offered Apple and Google sign-in,
 * which this app does not have. Buttons that do nothing are worse than no
 * buttons, so they are gone.
 *
 * Sign-in and sign-up share one form: the same two fields answer both, so
 * the only thing that changes is which button is pressed.
 */
export function LoginForm({ className, ...props }: React.ComponentProps<"div">) {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"login" | "register" | null>(null);

  async function submit(mode: "login" | "register") {
    setBusy(mode);
    setError(null);

    const response = await fetch("/api/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password, mode }),
    });

    if (!response.ok) {
      const body = (await response.json()) as { error?: string };
      setError(body.error ?? "That did not work. Try again.");
      setBusy(null);
      return;
    }

    router.push("/");
    router.refresh();
  }

  return (
    <div className={cn("flex flex-col gap-6", className)} {...props}>
      <Card>
        <CardHeader className="text-center">
          <CardTitle className="text-xl">Welcome to Daamly</CardTitle>
          <CardDescription>Find out what a product should cost in Nepal.</CardDescription>
        </CardHeader>
        <CardContent>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void submit("login");
            }}
          >
            <FieldGroup>
              <Field>
                <FieldLabel htmlFor="email">Email</FieldLabel>
                <Input
                  id="email"
                  type="email"
                  autoComplete="email"
                  placeholder="you@example.com"
                  required
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="password">Password</FieldLabel>
                <Input
                  id="password"
                  type="password"
                  autoComplete="current-password"
                  minLength={10}
                  required
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                />
                <FieldDescription>At least 10 characters.</FieldDescription>
              </Field>

              {error && (
                <Alert variant="destructive">
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              )}

              <Field>
                <Button type="submit" disabled={busy !== null}>
                  {busy === "login" && <LoaderCircleIcon className="animate-spin" />}
                  Sign in
                </Button>
              </Field>
              <FieldSeparator className="*:data-[slot=field-separator-content]:bg-card">New here?</FieldSeparator>
              <Field>
                <Button
                  type="button"
                  variant="outline"
                  disabled={busy !== null || !email || password.length < 10}
                  onClick={() => void submit("register")}
                >
                  {busy === "register" && <LoaderCircleIcon className="animate-spin" />}
                  Create an account
                </Button>
              </Field>
            </FieldGroup>
          </form>
        </CardContent>
      </Card>
      <FieldDescription className="px-6 text-center">
        Prices are what sellers listed when we last looked. Check the listing before you pay.
      </FieldDescription>
    </div>
  );
}
