// Moments as a visitor reads them, in their own timezone: quake watch's
// times (ADR 0024) and when the lottery's jackpots were read (ADR 0026).
// Imports nothing, so Node's tests run it as it is.

// "Dec 18, 2:11 PM", in the visitor's timezone.
const WHEN = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
export const whenText = (iso: string): string => WHEN.format(new Date(iso));

// "now", "38 min. ago", "5 hr. ago", "yesterday", "3 days ago".
const AGO = new Intl.RelativeTimeFormat("en-US", { style: "short", numeric: "auto" });
export function agoText(iso: string, nowMs: number): string {
  const s = Math.max(0, (nowMs - Date.parse(iso)) / 1000);
  if (s < 60) return AGO.format(0, "second");
  if (s < 3600) return AGO.format(-Math.floor(s / 60), "minute");
  if (s < 86400) return AGO.format(-Math.floor(s / 3600), "hour");
  return AGO.format(-Math.floor(s / 86400), "day");
}

// The visitor's timezone, by name and offset: "Pacific Standard Time (UTC−8)".
export function timezoneText(at: Date): string {
  const part = (timeZoneName: "long" | "shortOffset") =>
    new Intl.DateTimeFormat("en-US", { timeZoneName }).formatToParts(at).find((p) => p.type === "timeZoneName")?.value ?? "";
  const offset = part("shortOffset").replace("GMT", "UTC").replace("-", "−");
  const name = part("long");
  return name && offset && name !== offset ? `${name} (${offset})` : offset || name;
}
