import { useEffect, useRef } from "react";
import { reducedMotion } from "./hooks";

const GAP = 24;
const LIFE = 4200;

/** A dot grid where small clusters leak (red) and get sealed (green). The pointer scans it. */
export default function DotField() {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current!;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const still = reducedMotion();
    let w = 0, h = 0, frame = 0, lastSpawn = 0, visible = true;
    const clusters: { born: number; cells: [number, number][] }[] = [];
    const scanned = new Map<string, number>();

    const spawn = (born: number) => {
      // Keep clusters in the side bands so they never sit behind the headline or form.
      const band = Math.max(3, Math.floor((w - 860) / 2 / GAP));
      const left = Math.random() < 0.5;
      const cx = left ? 1 + Math.floor(Math.random() * band) : Math.floor(w / GAP) - 1 - Math.floor(Math.random() * band);
      // Narrow screens have no side bands, so leaks stay in the strip above the headline.
      const cy = w < 1000 ? 1 + Math.floor(Math.random() * 2) : 2 + Math.floor(Math.random() * Math.max(1, h / GAP - 4));
      const cells: [number, number][] = [[cx, cy]];
      while (cells.length < (w < 1000 ? 4 : 9)) {
        const [x, y] = cells[Math.floor(Math.random() * cells.length)];
        cells.push(Math.random() < 0.65 ? [x + (Math.random() < 0.5 ? -1 : 1), y] : [x, y + (Math.random() < 0.5 ? -1 : 1)]);
      }
      clusters.push({ born, cells });
    };

    const draw = (now: number) => {
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = "rgba(18,20,18,.13)";
      for (let x = GAP; x < w; x += GAP) for (let y = GAP; y < h; y += GAP) ctx.fillRect(x - 1, y - 1, 2, 2);
      for (const c of clusters) {
        c.cells.forEach(([x, y], i) => {
          const age = now - c.born - i * 90;
          if (age < 0 || age > LIFE) return;
          const alpha = Math.min(1, age / 200, (LIFE - age) / 900);
          ctx.fillStyle = age < LIFE * 0.5 ? `rgba(214,52,62,${alpha})` : `rgba(18,133,90,${alpha})`;
          ctx.fillRect(x * GAP - 2.5, y * GAP - 2.5, 5, 5);
        });
      }
      for (const [key, t] of scanned) {
        const age = now - t;
        if (age > 1600) { scanned.delete(key); continue; }
        const [x, y] = key.split(",").map(Number);
        ctx.fillStyle = age < 500 ? `rgba(214,52,62,${0.9 - age / 1000})` : `rgba(18,133,90,${1 - age / 1600})`;
        ctx.fillRect(x - 2, y - 2, 4, 4);
      }
    };

    const loop = (now: number) => {
      if (visible) {
        if (now - lastSpawn > 900) { spawn(now); lastSpawn = now; }
        while (clusters.length && now - clusters[0].born > LIFE + 900) clusters.shift();
        draw(now);
      }
      frame = requestAnimationFrame(loop);
    };

    const resize = () => {
      const dpr = Math.min(2, devicePixelRatio || 1);
      w = canvas.clientWidth; h = canvas.clientHeight;
      canvas.width = w * dpr; canvas.height = h * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (still) { clusters.length = 0; for (let i = 0; i < 4; i++) spawn(-LIFE * 0.7); draw(0); }
    };
    const move = (e: PointerEvent) => {
      const r = canvas.getBoundingClientRect();
      const px = e.clientX - r.left, py = e.clientY - r.top;
      const gx = Math.round(px / GAP) * GAP, gy = Math.round(py / GAP) * GAP;
      for (let dx = -2; dx <= 2; dx++) for (let dy = -2; dy <= 2; dy++)
        if (Math.hypot(gx + dx * GAP - px, gy + dy * GAP - py) < 44) scanned.set(`${gx + dx * GAP},${gy + dy * GAP}`, performance.now());
    };

    resize();
    const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting; });
    io.observe(canvas);
    addEventListener("resize", resize);
    if (!still) { addEventListener("pointermove", move, { passive: true }); frame = requestAnimationFrame(loop); }
    return () => { cancelAnimationFrame(frame); io.disconnect(); removeEventListener("resize", resize); removeEventListener("pointermove", move); };
  }, []);

  return <canvas ref={ref} className="lp-dots" aria-hidden />;
}
