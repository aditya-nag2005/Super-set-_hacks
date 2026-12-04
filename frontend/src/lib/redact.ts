// Defence in depth only: the server must redact before sending.
const SENSITIVE = /ssn|risk_score|email|phone|address|balance|token|secret|password/i;

export function redact(value: unknown, key = ""): unknown {
  if (SENSITIVE.test(key) && value !== null && typeof value !== "object") return "••••";
  if (Array.isArray(value)) return value.map((v) => redact(v, key));
  if (value && typeof value === "object")
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, redact(v, k)]));
  if (typeof value === "string")
    return value.replace(/[\w.+-]+@[\w-]+\.[\w.]+/g, "••••").replace(/\+?\d[\d-]{7,}\d/g, "••••");
  return value;
}
