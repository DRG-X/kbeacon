type Preference = "usage" | "crashes";
type Counter =
  "source_check" | "doctor_run" | "browser_error" | "unhandled_rejection";

const groups = {
  usage: ["source_check", "doctor_run"],
  crashes: ["browser_error", "unhandled_rejection"],
} as const;

const key = (value: string) => `roslens-local-diagnostics.${value}`;

export function consent(preference: Preference): boolean {
  try {
    return localStorage.getItem(key(preference)) === "on";
  } catch {
    return false;
  }
}

export function setConsent(preference: Preference, enabled: boolean): void {
  try {
    if (enabled) {
      localStorage.setItem(key(preference), "on");
    } else {
      localStorage.removeItem(key(preference));
      clearCounters(preference);
    }
  } catch {
    // An unavailable storage context leaves local diagnostics off.
  }
}

export function clearCounters(preference: Preference): boolean {
  try {
    for (const event of groups[preference]) localStorage.removeItem(key(event));
    return true;
  } catch {
    return false;
  }
}

export function counter(event: Counter): number {
  try {
    const value = Number(localStorage.getItem(key(event)));
    return Number.isSafeInteger(value) && value >= 0 && value <= 65_535
      ? value
      : 0;
  } catch {
    return 0;
  }
}

export function count(event: Counter): void {
  const preference =
    event === "source_check" || event === "doctor_run" ? "usage" : "crashes";
  if (!consent(preference)) return;
  try {
    localStorage.setItem(
      key(event),
      String(Math.min(65_535, counter(event) + 1)),
    );
  } catch {
    // Local diagnostic counts are optional.
  }
}
