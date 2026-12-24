/**
 * Money, written the way Nepal writes it.
 *
 * South Asian grouping puts a separator after the last three digits and then
 * every two: 126919 is १,२६,९१९ -- "one lakh twenty-six thousand". Western
 * grouping renders the same number 126,919, which a Nepali shopper reads as
 * wrong in the same way "1,26,919" reads as wrong in London.
 *
 * This matters more than a formatting nicety. The comparison is asking
 * someone to trust it with a purchase, and prices written in a foreign
 * grouping are the first sign that a site was not built for them.
 */

const LAKH_GROUPING = /\B(?=(\d{2})+(?!\d))/g;

export function npr(amount: number): string {
  const rupees = Math.round(amount);
  const sign = rupees < 0 ? "-" : "";
  const digits = String(Math.abs(rupees));

  if (digits.length <= 3) {
    return `${sign}रु ${digits}`;
  }

  // Last three digits stand alone; everything before them groups in twos.
  const tail = digits.slice(-3);
  const head = digits.slice(0, -3).replace(LAKH_GROUPING, ",");

  return `${sign}रु ${head},${tail}`;
}

/** A price difference, always signed, so "same price" is distinguishable. */
export function delta(amount: number): string {
  if (amount === 0) return "same price";
  return `${amount > 0 ? "+" : "−"}${npr(Math.abs(amount)).replace("रु ", "रु ")}`;
}

export function percent(value: number): string {
  return `${Math.round(value)}%`;
}

/**
 * How long ago, in the words a person would use.
 *
 * Deliberately coarse. A price observed "4 hours ago" and one observed "3
 * hours and 51 minutes ago" are equally fresh, and the precision would imply
 * the number means more than it does.
 */
export function ago(iso: string, now: Date = new Date()): string {
  const then = new Date(iso);
  const minutes = Math.max(0, Math.round((now.getTime() - then.getTime()) / 60000));

  if (minutes < 2) return "just now";
  if (minutes < 60) return `${minutes} minutes ago`;

  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} ${hours === 1 ? "hour" : "hours"} ago`;

  const days = Math.round(hours / 24);
  if (days < 7) return `${days} ${days === 1 ? "day" : "days"} ago`;

  return then.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

/**
 * Model spend in US dollars. Below a dollar the cents alone would round a
 * whole day of scans to "$0.00", so small amounts keep four places.
 */
export function usd(amount: number): string {
  if (amount === 0) return "$0";
  return amount < 1 ? `$${amount.toFixed(4)}` : `$${amount.toFixed(2)}`;
}

const COMPACT = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });

/** Token counts, which run to millions: 1.2M rather than 1,234,567. */
export function compact(value: number): string {
  return COMPACT.format(value);
}

/** A duration: milliseconds under a second, seconds above. */
export function duration(ms: number): string {
  if (ms === 0) return "—";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}
