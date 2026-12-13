/**
 * Stand-in data, until the API has routes.
 *
 * Built from listings that look like the real thing -- the titles Daraz and
 * Hamrobazaar actually write, the spreads Nepali electronics actually carry,
 * the grey-import and no-bill wording sellers actually use. Designing against
 * tidy invented data is how interfaces end up unable to show a listing with
 * no price, a seller who only delivers inside the valley, or a row the
 * matcher is unsure about.
 */

import type { Allowance, Scan } from "./types";

const HOURS = 3600_000;

function hoursAgo(hours: number): string {
  return new Date(Date.now() - hours * HOURS).toISOString();
}

export const scans: Scan[] = [
  {
    id: "vostro-3520",
    product: "Dell Vostro 15 3520",
    observedAt: hoursAgo(3),
    quotedNpr: 131_500,
    storesSearched: 7,
    storesFailed: 1,
    cachedReason: null,
    undisclosedCount: 2,
    summary: {
      // Six listings are shown; the charger among them is flagged as an
      // outlier and left out of the statistics, as build_price_table does.
      count: 5,
      lowNpr: 98_400,
      medianNpr: 122_000,
      highNpr: 131_500,
      spreadPct: 33.6,
    },
    verdict: {
      recommendation:
        "Take the NeoStore listing at रु 1,18,900. It is the cheapest unit that still carries a Nepali warranty, and the two below it give that up to save about रु 20,000.",
      spreadExplanation:
        "The spread is almost entirely warranty and paperwork. The cheapest two are grey imports sold without a VAT bill; the dearest is the same machine with official cover and a bill you can claim against.",
      caveats: [
        "The Hamrobazaar seller has not stated delivery, so the total may be higher outside the valley.",
        "Confirm the warranty is Nepali rather than international before paying.",
      ],
      cites: ["neostore-1", "smartdoko-2", "hamro-3"],
      modelUsed: "nvidia/nemotron-3.5-super-vl:free",
      isGrounded: true,
    },
    rows: [
      {
        id: "hamro-3",
        store: "hamrobazaar.com",
        title: "Dell Vostro 3520 i5 12th Gen 16GB 512GB — HK Version, No Warranty",
        url: "https://hamrobazaar.com/p/3",
        landedNpr: 98_400,
        deltaVsBestNpr: 0,
        condition: "new",
        shippingKnown: false,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.9,
        matchReasons: ["Brand Dell present", "Model Vostro 15 3520 present in the title"],
        drivers: [
          { driver: "grey_import", quote: "16GB 512GB — HK Version, No Warranty" },
          { driver: "no_warranty", quote: "HK Version, No Warranty" },
          { driver: "cash_on_delivery", quote: "COD available inside ring road" },
          { driver: "inside_valley_only", quote: "COD available inside ring road" },
        ],
      },
      {
        id: "smartdoko-2",
        store: "smartdoko.com",
        title: "Dell Vostro 3520 Core i5 16GB 512GB SSD (No Bill)",
        url: "https://smartdoko.com/p/2",
        landedNpr: 109_000,
        deltaVsBestNpr: 10_600,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.95,
        matchReasons: [
          "Brand Dell present",
          "Model Vostro 15 3520 present in the title",
          "Configuration matches",
        ],
        drivers: [
          { driver: "no_bill", quote: "16GB 512GB SSD (No Bill)" },
          { driver: "free_delivery", quote: "shipping stated as free" },
        ],
      },
      {
        id: "neostore-1",
        store: "neostore.com.np",
        title: 'Dell Vostro 3520 15.6" Core i5 12th Gen 16GB 512GB SSD',
        url: "https://neostore.com.np/p/1",
        landedNpr: 118_900,
        deltaVsBestNpr: 20_500,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.95,
        matchReasons: [
          "Brand Dell present",
          "Model Vostro 15 3520 present in the title",
          "Configuration matches",
        ],
        drivers: [
          { driver: "official_warranty", quote: "1 Year Official Nepali Warranty" },
          { driver: "vat_bill", quote: "VAT bill available" },
        ],
      },
      {
        id: "itti-4",
        store: "itti.com.np",
        title: "Dell Vostro 15 3520 Laptop — 12th Gen i5, 16GB RAM, 512GB SSD",
        url: "https://itti.com.np/p/4",
        landedNpr: 126_919,
        deltaVsBestNpr: 28_519,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.95,
        matchReasons: ["Brand Dell present", "Model Vostro 15 3520 present in the title"],
        drivers: [
          { driver: "official_warranty", quote: "with 1 year warranty" },
          { driver: "vat_bill", quote: "Tax invoice provided" },
        ],
      },
      {
        id: "oliz-5",
        store: "oliz.com.np",
        title: "Dell Vostro 3520 i5 1235U 16GB 512GB — Official Warranty",
        url: "https://oliz.com.np/p/5",
        landedNpr: 131_500,
        deltaVsBestNpr: 33_100,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.9,
        matchReasons: ["Brand Dell present", "Title is 88% similar"],
        drivers: [
          { driver: "official_warranty", quote: "16GB 512GB — Official Warranty" },
          { driver: "vat_bill", quote: "VAT bill" },
        ],
      },
      {
        id: "daraz-6",
        store: "daraz.com.np",
        title: "Dell Vostro 15 3520 Original 65W Type-C Charger",
        url: "https://daraz.com.np/p/6",
        landedNpr: 2_350,
        deltaVsBestNpr: -96_050,
        condition: "new",
        shippingKnown: true,
        isOutlier: true,
        matchVerdict: "likely",
        matchConfidence: 0.6,
        matchReasons: ["Brand Dell present", "Title is 72% similar"],
        drivers: [],
      },
    ],
    usedRows: [
      {
        id: "hamro-used-7",
        store: "hamrobazaar.com",
        title: "Dell Vostro 3520 — 8 months used, box and bill available",
        url: "https://hamrobazaar.com/p/7",
        landedNpr: 82_000,
        deltaVsBestNpr: 0,
        condition: "used",
        shippingKnown: false,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.9,
        matchReasons: [
          "Brand Dell present",
          "Model Vostro 15 3520 present in the title",
          "Listed as used, so its price is not comparable to new",
        ],
        drivers: [
          { driver: "used", quote: "listed as used" },
          { driver: "vat_bill", quote: "box and bill available" },
        ],
      },
    ],
    variantRows: [
      {
        id: "variant-8",
        store: "smartdoko.com",
        title: "Dell Vostro 3520 Core i5 8GB 512GB SSD",
        url: "https://smartdoko.com/p/8",
        landedNpr: 94_500,
        deltaVsBestNpr: 0,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "variant",
        matchConfidence: 0.5,
        matchReasons: ["Brand Dell present", "Wanted 16GB, listing states 8GB, 512GB"],
        drivers: [{ driver: "no_bill", quote: "no bill" }],
      },
    ],
  },
  {
    id: "iphone-15-pro",
    product: "Apple iPhone 15 Pro 256GB",
    observedAt: hoursAgo(27),
    quotedNpr: null,
    storesSearched: 5,
    storesFailed: 0,
    cachedReason: "Answered from a near-identical photo scanned 6h ago",
    undisclosedCount: 4,
    summary: {
      count: 4,
      lowNpr: 171_500,
      medianNpr: 184_000,
      highNpr: 198_000,
      spreadPct: 15.5,
    },
    verdict: {
      recommendation:
        "The Daraz listing at रु 1,89,000 is the one to take. It is रु 17,500 more than the cheapest, and that difference is the Nepali warranty.",
      spreadExplanation:
        "Grey-import stock arriving through Hong Kong and Dubai sets the floor. Official stock carries a 15% premium, which is roughly what a warranty claim would cost you out of pocket.",
      caveats: ["Four sellers listed this without a price. They are not in the comparison."],
      cites: ["daraz-p1"],
      modelUsed: "google/gemma-4-31b-it:free",
      isGrounded: true,
    },
    rows: [
      {
        id: "hamro-p3",
        store: "hamrobazaar.com",
        title: "iPhone 15 Pro 256GB Natural Titanium — Dubai stock, no warranty",
        url: "https://hamrobazaar.com/p/p3",
        landedNpr: 171_500,
        deltaVsBestNpr: 0,
        condition: "new",
        shippingKnown: false,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.95,
        matchReasons: ["Brand Apple present", "Configuration matches"],
        drivers: [
          { driver: "grey_import", quote: "Natural Titanium — Dubai stock" },
          { driver: "no_warranty", quote: "Dubai stock, no warranty" },
        ],
      },
      {
        id: "daraz-p1",
        store: "daraz.com.np",
        title: "Apple iPhone 15 Pro 256GB Natural Titanium — Official Warranty",
        url: "https://daraz.com.np/p/p1",
        landedNpr: 189_000,
        deltaVsBestNpr: 17_500,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "exact",
        matchConfidence: 1,
        matchReasons: ["EAN 194253431879 matches exactly"],
        drivers: [
          { driver: "official_warranty", quote: "256GB Natural Titanium — Official Warranty" },
          { driver: "vat_bill", quote: "VAT bill available" },
          { driver: "cash_on_delivery", quote: "Cash on delivery" },
        ],
      },
      {
        id: "oliz-p2",
        store: "oliz.com.np",
        title: "Apple iPhone 15 Pro 256 GB — Nepali Warranty",
        url: "https://oliz.com.np/p/p2",
        landedNpr: 194_000,
        deltaVsBestNpr: 22_500,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.95,
        matchReasons: ["Brand Apple present", "Configuration matches"],
        drivers: [{ driver: "official_warranty", quote: "256 GB — Nepali Warranty" }],
      },
      {
        id: "neo-p4",
        store: "neostore.com.np",
        title: "Apple iPhone 15 Pro 256GB Blue Titanium",
        url: "https://neostore.com.np/p/p4",
        landedNpr: 198_000,
        deltaVsBestNpr: 26_500,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.9,
        matchReasons: ["Brand Apple present", "Configuration matches"],
        drivers: [{ driver: "free_delivery", quote: "shipping stated as free" }],
      },
    ],
    usedRows: [],
    variantRows: [
      {
        id: "variant-p5",
        store: "daraz.com.np",
        title: "Apple iPhone 15 Pro Max 256GB Natural Titanium",
        url: "https://daraz.com.np/p/p5",
        landedNpr: 215_000,
        deltaVsBestNpr: 0,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "variant",
        matchConfidence: 0.5,
        matchReasons: ["Brand Apple present", "Listing is the max model, not this one"],
        drivers: [{ driver: "official_warranty", quote: "Official Warranty" }],
      },
    ],
  },
  {
    id: "wh-1000xm5",
    product: "Sony WH-1000XM5",
    observedAt: hoursAgo(52),
    quotedNpr: null,
    storesSearched: 4,
    storesFailed: 0,
    cachedReason: null,
    undisclosedCount: 0,
    summary: { count: 3, lowNpr: 42_900, medianNpr: 46_500, highNpr: 49_900, spreadPct: 16.3 },
    verdict: {
      recommendation:
        "Oliz at रु 46,500 — the cheapest listing is the previous generation under a near-identical name.",
      spreadExplanation:
        "A narrow spread for electronics, because every seller here is carrying official stock.",
      caveats: [],
      cites: ["oliz-h1"],
      modelUsed: "google/gemma-4-31b-it:free",
      isGrounded: true,
    },
    rows: [
      {
        id: "daraz-h2",
        store: "daraz.com.np",
        title: "Sony WH-1000XM5 Wireless Noise Cancelling Headphones",
        url: "https://daraz.com.np/p/h2",
        landedNpr: 42_900,
        deltaVsBestNpr: 0,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.9,
        matchReasons: ["Brand Sony present", "Model WH-1000XM5 present in the title"],
        drivers: [{ driver: "free_delivery", quote: "Free delivery" }],
      },
      {
        id: "oliz-h1",
        store: "oliz.com.np",
        title: "Sony WH-1000XM5 — Official Warranty",
        url: "https://oliz.com.np/p/h1",
        landedNpr: 46_500,
        deltaVsBestNpr: 3_600,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.9,
        matchReasons: ["Brand Sony present", "Model WH-1000XM5 present in the title"],
        drivers: [{ driver: "official_warranty", quote: "WH-1000XM5 — Official Warranty" }],
      },
      {
        id: "neo-h3",
        store: "neostore.com.np",
        title: "Sony WH-1000XM5 Wireless Headphones Black",
        url: "https://neostore.com.np/p/h3",
        landedNpr: 49_900,
        deltaVsBestNpr: 7_000,
        condition: "new",
        shippingKnown: true,
        isOutlier: false,
        matchVerdict: "likely",
        matchConfidence: 0.9,
        matchReasons: ["Brand Sony present", "Model WH-1000XM5 present in the title"],
        drivers: [{ driver: "vat_bill", quote: "bill available" }],
      },
    ],
    usedRows: [],
    variantRows: [],
  },
];

export const allowance: Allowance = {
  spent: 12,
  limit: 50,
  resetsAt: new Date(new Date().setUTCHours(24, 0, 0, 0)).toISOString(),
};

export function findScan(id: string): Scan | undefined {
  return scans.find((scan) => scan.id === id);
}

/** What the cheapest and dearest offer differ by, across every scan. */
export function savingsIdentified(): number {
  return scans.reduce((total, scan) => {
    const { lowNpr, highNpr } = scan.summary;
    return total + (lowNpr !== null && highNpr !== null ? highNpr - lowNpr : 0);
  }, 0);
}
