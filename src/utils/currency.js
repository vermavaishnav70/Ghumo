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
  const formatted =
    code === "INR"
      ? rounded.toLocaleString("en-IN")
      : rounded.toLocaleString("en-US");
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

export const BUDGET_CURRENCIES = [
  "USD",
  "INR",
  "EUR",
  "GBP",
  "JPY",
  "AUD",
  "CAD",
  "SGD",
  "AED",
];

export const APPROX_FX_FROM_USD = {
  USD: 1,
  INR: 85,
  EUR: 0.92,
  GBP: 0.79,
  JPY: 155,
  AUD: 1.54,
  CAD: 1.38,
  SGD: 1.34,
  AED: 3.67,
  CHF: 0.88,
  TRY: 35,
  THB: 34,
  KRW: 1380,
};

const pickNiceStep = (rate) => {
  if (rate >= 500) return 50000;
  if (rate >= 100) return 10000;
  if (rate >= 40) return 5000;
  if (rate >= 15) return 1000;
  if (rate >= 3) return 500;
  return 100;
};

const roundToStep = (value, step) =>
  Math.max(step, Math.round(value / step) * step);

export const resolveBudgetFxRate = (
  currencyCode = "USD",
  { liveCurrency = null, liveFxRate = null } = {}
) => {
  const code = String(currencyCode || "USD").toUpperCase();
  if (code === "USD") return 1;
  if (
    liveCurrency &&
    String(liveCurrency).toUpperCase() === code &&
    Number(liveFxRate) > 0
  ) {
    return Number(liveFxRate);
  }
  return APPROX_FX_FROM_USD[code] || 1;
};

export const getBudgetSliderConfig = (
  currencyCode = "USD",
  { liveCurrency = null, liveFxRate = null } = {}
) => {
  const code = String(currencyCode || "USD").toUpperCase();
  const rate = resolveBudgetFxRate(code, { liveCurrency, liveFxRate });

  if (code === "INR") {
    return {
      currency: "INR",
      rate,
      step: 2000,
      min: 10000,
      max: 500000,
      ticks: [10000, 120000, 280000, 500000],
    };
  }

  const step = pickNiceStep(rate);
  const min = roundToStep(400 * rate, step);
  const max = roundToStep(12000 * rate, step);
  const tick2 = roundToStep(2500 * rate, step);
  const tick3 = roundToStep(5500 * rate, step);
  return {
    currency: code,
    rate,
    step,
    min,
    max,
    ticks: [min, tick2, tick3, max],
  };
};

export const usdToSliderValue = (usdAmount, config) => {
  const step = config?.step || 100;
  const raw = (Number(usdAmount) || 1200) * (config?.rate || 1);
  const stepped = Math.round((raw - config.min) / step) * step + config.min;
  return Math.max(config.min, Math.min(config.max, stepped));
};

export const sliderValueToUsd = (localValue, config) => {
  const rate = config?.rate || 1;
  return Math.max(100, Math.min(12000, Number(localValue) / rate));
};

export const describeBudgetTierFromUsd = (
  usdAmount,
  currencyCode = "USD",
  localAmount = null
) => {
  const code = String(currencyCode || "USD").toUpperCase();
  if (code === "INR" && Number.isFinite(Number(localAmount))) {
    const inr = Number(localAmount);
    if (inr <= 50000) return { label: "Backpacker", tier: "Low" };
    if (inr <= 160000) return { label: "Balanced", tier: "Medium" };
    if (inr <= 320000) return { label: "Comfort", tier: "High" };
    return { label: "Luxury", tier: "High" };
  }
  const n = Number(usdAmount) || 1200;
  if (n <= 1200) return { label: "Backpacker", tier: "Low" };
  if (n <= 3200) return { label: "Balanced", tier: "Medium" };
  if (n <= 6000) return { label: "Comfort", tier: "High" };
  return { label: "Luxury", tier: "High" };
};
