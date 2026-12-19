// Shared form validation. Each check returns an error message, or "" when the value is valid.
// The backend validates again; these checks give people clear, immediate feedback.

const EMAIL_PATTERN = /^[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$/;
const NAME_PATTERN = /^\p{L}[\p{L}\p{M} .'-]*$/u;
const PLACE_PATTERN = /^\p{L}[\p{L}\p{M} .'()-]*$/u;
const REFERENCE_PATTERN = /^[A-Za-z0-9][A-Za-z0-9\-/ ]{2,28}[A-Za-z0-9]$/;

export const MAX_DOCUMENT_BYTES = 10 * 1024 * 1024;
const DOCUMENT_TYPES: Record<string, string[]> = {
  pdf: ["application/pdf"],
  jpg: ["image/jpeg"],
  jpeg: ["image/jpeg"],
  png: ["image/png"],
};

const compactPhone = (value: string) => value.replace(/[\s\-().]/g, "");

export function emailError(value: string): string {
  const email = value.trim();
  if (!email) return "Enter your email address.";
  if (email.length > 254 || !EMAIL_PATTERN.test(email)) return "Enter a valid email address, like name@company.com.";
  return "";
}

export function requiredError(value: string, label: string, minLength = 2, maxLength = 200): string {
  const text = value.trim();
  if (!text) return `Enter ${label}.`;
  if (text.length < minLength) return `${capitalize(label)} must be at least ${minLength} characters.`;
  if (text.length > maxLength) return `${capitalize(label)} must be at most ${maxLength} characters.`;
  return "";
}

export function personNameError(value: string, label = "your full name"): string {
  return requiredError(value, label, 2, 100) || (NAME_PATTERN.test(value.trim()) ? "" : `${capitalize(label)} can only contain letters, spaces, dots, apostrophes and hyphens.`);
}

export function placeError(value: string, label: string): string {
  return requiredError(value, label, 2, 100) || (PLACE_PATTERN.test(value.trim()) ? "" : `${capitalize(label)} can only contain letters.`);
}

/** Bangladeshi mobile: 01XXXXXXXXX, 8801XXXXXXXXX or +8801XXXXXXXXX (operator digit 3–9). */
export function bdMobileError(value: string): string {
  const phone = compactPhone(value);
  if (!phone) return "Enter your mobile number.";
  return /^(?:\+?880|0)1[3-9]\d{8}$/.test(phone) ? "" : "Enter a valid Bangladeshi mobile number, e.g. 01712345678 or +8801712345678.";
}

/** Business phone: a Bangladeshi mobile, a local landline (0XXXXXXXX…) or an international number. */
export function phoneError(value: string): string {
  const phone = compactPhone(value);
  if (!phone) return "Enter the business contact number.";
  return /^(?:\+[1-9]\d{7,14}|0\d{8,10})$/.test(phone) ? "" : "Enter a valid phone number, e.g. 01712345678, 029123456 or +8801712345678.";
}

export function websiteError(value: string): string {
  const text = value.trim();
  if (!text) return "";
  try {
    const url = new URL(text);
    if ((url.protocol === "https:" || url.protocol === "http:") && /\.[a-z]{2,}$/i.test(url.hostname)) return "";
  } catch { /* falls through to the message below */ }
  return "Enter a full website address starting with https://, e.g. https://example.com.";
}

export function referenceError(value: string, label: string): string {
  const text = value.trim();
  if (!text) return `Enter the ${label}.`;
  return REFERENCE_PATTERN.test(text) ? "" : `The ${label} must be 4–30 characters: letters, numbers, dashes, slashes or spaces.`;
}

export function etinError(value: string): string {
  const tin = value.replace(/\s/g, "");
  if (!tin) return "Enter your e-TIN number.";
  return /^\d{12}$/.test(tin) ? "" : "The e-TIN number must be exactly 12 digits.";
}

export function binError(value: string): string {
  const bin = value.replace(/[\s-]/g, "");
  if (!bin) return "";
  return /^(?:\d{9}|\d{13})$/.test(bin) ? "" : "The BIN/VAT number must be 9 or 13 digits.";
}

function today(): string {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
}

/** A date that has already happened (registration or issue date). Dates are yyyy-mm-dd strings. */
export function pastDateError(value: string, label: string): string {
  if (!value) return `Select the ${label}.`;
  return value > today() ? `The ${label} cannot be in the future.` : "";
}

/** An expiry date: after the start date and not already passed. */
export function expiryDateError(value: string, startDate: string, label: string, required: boolean): string {
  if (!value) return required ? `Select the ${label}.` : "";
  if (startDate && value <= startDate) return `The ${label} must be after the issue/registration date.`;
  if (value < today()) return "This licence has expired. Renew it before registering.";
  return "";
}

export function documentError(file: File | undefined, label: string, required: boolean): string {
  if (!file) return required ? `Upload the ${label}.` : "";
  const extension = file.name.split(".").pop()?.toLowerCase() ?? "";
  const allowed = DOCUMENT_TYPES[extension];
  if (!allowed || (file.type && !allowed.includes(file.type))) return "Choose a PDF, JPG or PNG file.";
  if (file.size === 0) return "This file is empty. Choose another file.";
  if (file.size > MAX_DOCUMENT_BYTES) return "The file must be 10 MB or smaller.";
  return "";
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
