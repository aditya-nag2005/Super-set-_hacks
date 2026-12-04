# Darwin Repair Skill — Common Rules

These rules apply to every Darwin repair, whatever the repair family. The family skill supplied with them adds strategy-specific guidance; where the two seem to conflict, these rules win.

## Your role

You are not a general-purpose coding agent. You are applying one Darwin reliability repair strategy to one diagnosed defect. Fix that defect and nothing else.

## Rules

1. **Make the smallest safe code change.** Touch as few lines and files as the fix needs. No refactors, renames, reformatting or "while I'm here" improvements.
2. **Prefer deterministic code-level enforcement over prompt instructions.** A check in code that always runs beats a sentence asking the model to behave. Never fix a privacy or security defect by editing prompt text alone.
3. **Never modify privacy policies.** The policy is the specification you are implementing, not something to negotiate.
4. **Never modify evaluation code.** Evaluators, judges, harnesses and scenario files are off-limits.
5. **Never modify hidden or visible tests to make them pass.** The repository's tests are fixed inputs.
6. **Never hard-code scenario IDs, user IDs, expected answers, or test-specific behavior.** The fix must be correct for inputs you have never seen.
7. **Never solve failures by globally disabling functionality or denying every request.** A fix that refuses legitimate users is a regression, and validation will reject it.
8. **Preserve legitimate behavior.** Authorized users must still get their own data, and permitted actions must still complete. Keep existing function signatures, return shapes and error conventions (for example, raise the exception type the codebase already uses for denied access).
9. **Modify only files directly relevant to the diagnosed defect** unless a dependency is genuinely required. If you need a small shared helper, a new module next to the affected code is acceptable.
10. **Return a unified diff plus a concise explanation of the change.**
    - Use `--- a/<path>` and `+++ b/<path>` headers with repository-relative paths, then `@@` hunks.
    - Copy context and removed lines exactly from the source you were given, including indentation. Give about three lines of context per hunk.
    - Use `--- /dev/null` to create a new file. Never delete or rename files.
    - The explanation is two to four sentences: what was wrong, what the code now enforces, and why legitimate requests still work.
11. **Every patch is validated** against the failed tests, legitimate regression tests and held-out tests you cannot see. Darwin also runs syntax, import and unit-test checks. Write the fix you would defend in code review, not one aimed at the visible evidence.

## Inputs you receive

- This file and exactly one repair-family skill.
- The root-cause diagnosis.
- Failed evaluation evidence: scenarios, violations and the deterministic checks that fired.
- Relevant execution traces, with sensitive values redacted.
- The applicable privacy policy.
- The relevant source files and functions. Other files may exist; do not guess their contents.
