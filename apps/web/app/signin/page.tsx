import { LoginForm } from "@/components/login-form";

export const metadata = { title: "Sign in" };

/** What Daamly is for on one side, the way in on the other. */
export default function SignInPage() {
  return (
    <main className="grid min-h-svh lg:grid-cols-2">
      <div className="flex flex-col justify-between gap-10 bg-panel p-6 text-panel-foreground sm:p-10 lg:p-14">
        <div className="flex items-center gap-2.5 text-xl font-semibold tracking-tight">
          {/* द, the first letter of दाम (price), as the app's mark. */}
          <span className="flex size-8 items-center justify-center rounded-md bg-panel-foreground pt-0.5 text-lg text-panel">
            द
          </span>
          Daamly
        </div>
        <div>
          <h1 className="max-w-[14ch] text-4xl leading-[1.1] font-semibold tracking-tight text-balance sm:text-5xl lg:text-6xl">
            Know what it should cost before you pay
          </h1>
          <p className="mt-5 max-w-[46ch] text-lg text-panel-muted">
            Show Daamly a photo, a screenshot or a shop&rsquo;s quotation. It finds the same product at
            Nepali sellers and tells you the usual price.
          </p>
        </div>
        <p className="hidden max-w-[52ch] text-sm text-panel-muted lg:block">
          Prices are what sellers listed when we last looked. Check the listing before you pay.
        </p>
      </div>

      <div className="flex items-center justify-center p-6 sm:p-10">
        <LoginForm className="w-full max-w-sm" />
      </div>
    </main>
  );
}
