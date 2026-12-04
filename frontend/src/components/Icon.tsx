const PATHS = {
  pass: "M3.5 8.5l3 3 6-7",
  fail: "M4.5 4.5l7 7m0-7l-7 7",
  run: "M8 5.2a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6z",
  wait: "M8 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
  lock: "M4.5 7.5h7v5h-7zM6 7.5V6a2 2 0 0 1 4 0v1.5",
  copy: "M6 6h7v7H6zM3.5 10V3.5H10",
  out: "M6 4h6v6M12 4l-8 8",
};
export type IconName = keyof typeof PATHS;

export default function Icon({ name, className = "", label }: { name: IconName; className?: string; label?: string }) {
  return (
    <svg viewBox="0 0 16 16" width="14" height="14" fill={name === "run" ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.7"
      strokeLinecap="round" strokeLinejoin="round" className={`inline-block shrink-0 ${className}`} role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      <path d={PATHS[name]} />
    </svg>
  );
}
