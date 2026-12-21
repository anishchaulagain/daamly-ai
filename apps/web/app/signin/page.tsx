import { LoginForm } from "@/components/login-form";

export const metadata = { title: "Sign in" };

/** shadcn/ui's login-03 layout. */
export default function SignInPage() {
  return (
    <div className="flex min-h-svh flex-col items-center justify-center gap-6 bg-muted p-6 md:p-10">
      <div className="flex w-full max-w-sm flex-col gap-6">
        <div className="flex items-center gap-2 self-center font-medium">
          <span className="flex size-6 items-center justify-center rounded-md bg-primary pb-0.5 text-sm font-semibold text-primary-foreground">
            द
          </span>
          Daamly
        </div>
        <LoginForm />
      </div>
    </div>
  );
}
