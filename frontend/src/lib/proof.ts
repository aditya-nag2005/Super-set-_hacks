import type { RunState } from "../store";
import type { Validation } from "../types";

export type Shown = { v?: Validation; version?: number; note?: string };

/**
 * Which validation the proof gate shows.
 * - a version picked in the switcher;
 * - once a pull request exists, the version it was opened from (the newest accepted one);
 * - the live validation of the current iteration;
 * - otherwise the newest accepted (or newest validated) version, so earlier results
 *   stay visible while the next fixes are proposed or awaiting approval.
 */
export function shownValidation(s: Pick<RunState, "validation" | "validations" | "versions" | "viewVersion" | "prUrl" | "iteration">): Shown {
  if (s.viewVersion != null) return s.viewVersion > 0 ? { v: s.validations[s.viewVersion], version: s.viewVersion } : { version: 0 };
  const accepted = [...s.versions].reverse().find((x) => x.version > 0 && x.accepted)?.version;
  if (s.prUrl && accepted !== undefined && s.validations[accepted]) return { v: s.validations[accepted], version: accepted, note: "pull request" };
  if (s.validation) return { v: s.validation, version: s.validation.iteration };
  const latest = Object.keys(s.validations).map(Number).sort((a, b) => b - a)[0];
  const pick = accepted ?? latest;
  if (pick !== undefined && s.validations[pick]) return { v: s.validations[pick], version: pick, note: "latest validated" };
  return {};
}
