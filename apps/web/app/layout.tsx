import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "भाउ · Bhau",
  description: "What it is, where to buy it, and what it should actually cost in Nepal.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <head>
        {/* Mukta covers Devanagari and Latin in one family, which a product
            called भाउ needs and most UI faces do not have. */}
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="" />
        <link
          href="https://fonts.googleapis.com/css2?family=Mukta:wght@400;600;800&display=swap"
          rel="stylesheet"
        />
      </head>
      <body className="min-h-dvh">
        <Header />
        <main className="mx-auto max-w-5xl px-5 pb-24 sm:px-8">{children}</main>
        <Footer />
      </body>
    </html>
  );
}

function Header() {
  return (
    <header className="border-b border-rule">
      <div className="mx-auto flex max-w-5xl items-center gap-8 px-5 py-4 sm:px-8">
        <Link href="/" className="flex items-baseline gap-2">
          <span className="text-xl font-extrabold text-verdigris">भाउ</span>
          <span className="text-sm text-ink-faint">bhau</span>
        </Link>

        <nav className="flex items-center gap-6 text-sm">
          <Link href="/" className="text-ink-soft hover:text-ink">
            Scans
          </Link>
          <Link href="/scan/new" className="text-ink-soft hover:text-ink">
            New scan
          </Link>
        </nav>
      </div>
    </header>
  );
}

function Footer() {
  return (
    <footer className="mx-auto max-w-5xl px-5 pb-12 text-sm text-ink-faint sm:px-8">
      <p className="max-w-[60ch]">
        Prices are what sellers listed when we last looked. Check the listing before you pay.
      </p>
    </footer>
  );
}
