const CURRENCY_SYMBOLS = {
  USD: "$",
  INR: "₹",
  EUR: "€",
  GBP: "£",
  JPY: "¥",
  TRY: "₺",
  THB: "฿",
  KRW: "₩",
  CHF: "CHF ",
  SGD: "S$",
  AUD: "A$",
  CAD: "C$",
};

const TIMEZONE_CURRENCY_MAP = {
  "Asia/Kolkata": "INR",
  "Asia/Calcutta": "INR",
  "Europe/London": "GBP",
  "Asia/Tokyo": "JPY",
  "Europe/Paris": "EUR",
  "Europe/Berlin": "EUR",
  "Europe/Rome": "EUR",
  "Europe/Madrid": "EUR",
  "Europe/Lisbon": "EUR",
  "Europe/Amsterdam": "EUR",
  "Europe/Vienna": "EUR",
  "Europe/Brussels": "EUR",
  "Europe/Dublin": "EUR",
  "Europe/Athens": "EUR",
  "Europe/Helsinki": "EUR",
  "Europe/Zurich": "CHF",
  "Europe/Istanbul": "TRY",
  "Europe/Prague": "CZK",
  "Asia/Dubai": "AED",
  "Asia/Singapore": "SGD",
  "Asia/Bangkok": "THB",
  "Asia/Seoul": "KRW",
  "Asia/Jakarta": "IDR",
  "Asia/Ho_Chi_Minh": "VND",
  "Australia/Sydney": "AUD",
  "Australia/Melbourne": "AUD",
  "Australia/Brisbane": "AUD",
  "Australia/Perth": "AUD",
  "America/Toronto": "CAD",
  "America/Vancouver": "CAD",
  "America/Montreal": "CAD",
  "America/Lima": "PEN",
  "Africa/Cairo": "EGP",
  "Africa/Casablanca": "MAD",
  "Atlantic/Reykjavik": "ISK",
  "Europe/Oslo": "NOK",
  "Europe/Stockholm": "SEK",
  "Europe/Copenhagen": "DKK",
  "America/New_York": "USD",
  "America/Chicago": "USD",
  "America/Denver": "USD",
  "America/Los_Angeles": "USD",
};

const REGION_CURRENCY_MAP = {
  IN: "INR",
  GB: "GBP",
  UK: "GBP",
  JP: "JPY",
  FR: "EUR",
  DE: "EUR",
  IT: "EUR",
  ES: "EUR",
  PT: "EUR",
  NL: "EUR",
  AT: "EUR",
  BE: "EUR",
  IE: "EUR",
  GR: "EUR",
  FI: "EUR",
  CH: "CHF",
  TR: "TRY",
  CZ: "CZK",
  AE: "AED",
  SG: "SGD",
  TH: "THB",
  KR: "KRW",
  ID: "IDR",
  VN: "VND",
  AU: "AUD",
  CA: "CAD",
  PE: "PEN",
  EG: "EGP",
  MA: "MAD",
  IS: "ISK",
  NO: "NOK",
  SE: "SEK",
  DK: "DKK",
  US: "USD",
};

export const detectBrowserCurrency = () => {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (tz && TIMEZONE_CURRENCY_MAP[tz]) {
      return TIMEZONE_CURRENCY_MAP[tz];
    }
  } catch {
    // Ignore Intl errors in restricted environments
  }

  try {
    const lang =
      (typeof navigator !== "undefined" &&
        (navigator.languages?.[0] || navigator.language)) ||
      "";
    const parts = lang.split(/[-_]/);
    if (parts.length >= 2) {
      const region = parts[parts.length - 1].toUpperCase();
      if (REGION_CURRENCY_MAP[region]) {
        return REGION_CURRENCY_MAP[region];
      }
    }
  } catch {
    // Ignore navigator errors
  }

  return "USD";
};

export const formatCurrencyAmount = (amount, currencyCode = "USD") => {
  const code = String(currencyCode || "USD").toUpperCase();
  const num = Number(amount || 0);
  const rounded = Number.isFinite(num) ? Math.round(num) : 0;
  const formatted = rounded.toLocaleString();
  const symbol = CURRENCY_SYMBOLS[code];
  if (symbol) {
    return `${symbol}${formatted}`;
  }
  return `${code} ${formatted}`;
};

export const convertUsdAmount = (
  amountUsd,
  { displayCurrency = "USD", localCurrency = "USD", fxRate = 1 } = {}
) => {
  const base = Number(amountUsd || 0);
  if (
    displayCurrency === "USD" ||
    localCurrency === "USD" ||
    !fxRate ||
    fxRate <= 0
  ) {
    return base;
  }
  return Math.round(base * fxRate);
};

export const convertCostFieldAmount = (
  localAmount,
  { displayCurrency = "USD", localCurrency = "USD", fxRate = 1 } = {}
) => {
  const val = Number(localAmount || 0);
  if (
    displayCurrency === localCurrency ||
    localCurrency === "USD" ||
    !fxRate ||
    fxRate <= 0
  ) {
    return val;
  }
  return Math.round(val / fxRate);
};
