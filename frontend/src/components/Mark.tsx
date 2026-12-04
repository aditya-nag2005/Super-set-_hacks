/** A branch that splits and returns: find, fix, hand back for review. */
export default function Mark({ size = 36, tile = "#ebeae6", line = "#111110" }: { size?: number; tile?: string; line?: string }) {
  return (
    <svg viewBox="0 0 32 32" width={size} height={size} aria-hidden>
      <rect width="32" height="32" rx="8" fill={tile} />
      <path d="M10 7v18M10 12c8 0 12 1 12 6s-4 5-12 5" fill="none" stroke={line} strokeWidth="2.4" strokeLinecap="round" />
      <circle cx="22" cy="18" r="3.2" fill="#43bd88" stroke={line} strokeWidth="1.5" />
    </svg>
  );
}
