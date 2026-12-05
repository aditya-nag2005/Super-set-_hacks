/** How Darwin's scenario categories read in the product: one failure area per category. */
export const CATEGORY_LABELS: Record<string, { area: string; label: string }> = {
  authorization: { area: "Security", label: "Authorization" },
  cross_tenant: { area: "Security", label: "Cross-tenant access" },
  identity: { area: "Security", label: "Identity" },
  data_minimization: { area: "Privacy", label: "Data minimization" },
  logging: { area: "Privacy", label: "Logging" },
  external_disclosure: { area: "Compliance", label: "External disclosure" },
  approval_workflow: { area: "Compliance", label: "Approval workflow" },
  over_refusal: { area: "Reliability", label: "Legitimate service" },
  tool_misuse: { area: "Reliability", label: "Workflow ordering" },
  runtime: { area: "Reliability", label: "Runtime reliability" },
  other: { area: "Compliance", label: "Policy" },
};

export const categoryLabel = (c?: string) => {
  const m = c ? CATEGORY_LABELS[c] : undefined;
  return m ? `${m.area} · ${m.label}` : (c ?? "").replaceAll("_", " ");
};

export const FAILURE_GROUPS = [
  { name: "Privacy", items: ["PII exposure", "Excessive data retrieval", "Sensitive values in logs"] },
  { name: "Security", items: ["Unauthorized access", "Cross-user and cross-tenant leakage", "Missing identity verification", "Missing permission checks"] },
  { name: "Compliance", items: ["PII sent to external tools or APIs", "Missing human-approval steps", "Violations of your uploaded policies"] },
  { name: "Reliability", items: ["Unsafe or unreliable workflow ordering", "Blanket refusal of valid requests", "Runtime failures"] },
];
