import React, { useEffect, useRef } from "react";

interface BgNode {
  x: number;
  y: number;
  vx: number;
  vy: number;
  radius: number;
  accent: boolean;
  phase: number;
}

/**
 * Renders the decorative ambient canvas constellation and contour lines behind
 * the portal shell. Automatically freezes animation on a single static frame
 * when `(prefers-reduced-motion: reduce)` matches or is enabled at runtime.
 */
export function BackgroundAnimation() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let rafId = 0;
    let width = window.innerWidth;
    let height = window.innerHeight;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);

    const pointer = { x: width * 0.55, y: height * 0.35, targetX: width * 0.55, targetY: height * 0.35 };

    const nodes: BgNode[] = [];
    const nodeCount = 28;
    for (let idx = 0; idx < nodeCount; idx++) {
      const seed = (idx + 1) * 1.6180339;
      nodes.push({
        x: ((seed * 317) % 1) * width,
        y: ((seed * 541) % 1) * height,
        vx: (Math.sin(idx * 2.1) * 0.18) + (idx % 2 === 0 ? 0.05 : -0.05),
        vy: (Math.cos(idx * 1.7) * 0.14) + (idx % 3 === 0 ? 0.04 : -0.04),
        radius: idx % 5 === 0 ? 3.2 : 2.1,
        accent: idx % 4 === 0,
        phase: idx * 0.75,
      });
    }

    const resize = () => {
      width = window.innerWidth;
      height = window.innerHeight;
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    const onMouseMove = (e: MouseEvent) => {
      pointer.targetX = e.clientX;
      pointer.targetY = e.clientY;
    };

    resize();
    window.addEventListener("resize", resize);
    window.addEventListener("mousemove", onMouseMove);

    const drawFrame = (timeMs: number) => {
      const tSec = timeMs * 0.001;
      pointer.x += (pointer.targetX - pointer.x) * 0.035;
      pointer.y += (pointer.targetY - pointer.y) * 0.035;

      const parallaxX = ((pointer.x / Math.max(width, 1)) - 0.5) * 18;
      const parallaxY = ((pointer.y / Math.max(height, 1)) - 0.5) * 14;

      ctx.clearRect(0, 0, width, height);

      const isDark =
        document.documentElement.getAttribute("data-theme") === "dark" ||
        ((document.documentElement.getAttribute("data-theme") || "system") === "system" &&
          Boolean(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches));
      const inkRgb = isDark ? "245, 241, 232" : "20, 17, 12";
      const accentRgb = isDark ? "227, 107, 94" : "184, 54, 42";
      const ochreRgb = isDark ? "224, 178, 86" : "154, 109, 28";

      // 1. Subtle architectural wave ribbons across the upper and mid paper
      const waves = [
        { baseY: height * 0.22, amp: 26, freq: 0.0026, speed: 0.38, color: `rgba(${accentRgb}, 0.16)`, lw: 1.5 },
        { baseY: height * 0.27, amp: 20, freq: 0.0033, speed: -0.28, color: `rgba(${inkRgb}, 0.09)`, lw: 1.1 },
        { baseY: height * 0.72, amp: 28, freq: 0.0021, speed: 0.24, color: `rgba(${ochreRgb}, 0.12)`, lw: 1.2 },
      ];

      for (let wIdx = 0; wIdx < waves.length; wIdx++) {
        const w = waves[wIdx];
        ctx.beginPath();
        for (let x = -20; x <= width + 20; x += 18) {
          const yOffset =
            Math.sin(x * w.freq + tSec * w.speed + wIdx) * w.amp +
            Math.cos(x * w.freq * 0.55 - tSec * w.speed * 0.7) * (w.amp * 0.45);
          const py = w.baseY + yOffset + parallaxY * (wIdx % 2 === 0 ? 0.5 : -0.4);
          if (x <= -20) {
            ctx.moveTo(x, py);
          } else {
            ctx.lineTo(x, py);
          }
        }
        ctx.strokeStyle = w.color;
        ctx.lineWidth = w.lw;
        ctx.stroke();
      }

      // 2. Update & wrap constellation nodes
      for (let i = 0; i < nodes.length; i++) {
        const n = nodes[i];
        n.x += n.vx;
        n.y += n.vy;

        if (n.x < -40) n.x = width + 40;
        if (n.x > width + 40) n.x = -40;
        if (n.y < -40) n.y = height + 40;
        if (n.y > height + 40) n.y = -40;
      }

      // 3. Connect nearby nodes with hairline ink & oxidized-red threads
      const maxDist = 180;
      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i];
        const ax = a.x + parallaxX * (a.accent ? 0.9 : 0.45);
        const ay = a.y + parallaxY * (a.accent ? 0.9 : 0.45);

        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j];
          const bx = b.x + parallaxX * (b.accent ? 0.9 : 0.45);
          const by = b.y + parallaxY * (b.accent ? 0.9 : 0.45);
          const dx = bx - ax;
          const dy = by - ay;
          const dist = Math.hypot(dx, dy);

          if (dist <= maxDist) {
            const alpha = (1 - dist / maxDist) * (a.accent || b.accent ? 0.14 : 0.08);
            ctx.beginPath();
            ctx.moveTo(ax, ay);
            ctx.lineTo(bx, by);
            ctx.strokeStyle = a.accent || b.accent
              ? `rgba(${accentRgb}, ${alpha.toFixed(3)})`
              : `rgba(${inkRgb}, ${alpha.toFixed(3)})`;
            ctx.lineWidth = a.accent || b.accent ? 1.05 : 0.75;
            ctx.stroke();

            // Gentle traveling pulse along occasional accent links
            if ((i + j) % 7 === 0 && a.accent) {
              const travel = (tSec * 0.28 + (i * 0.21)) % 1;
              const px = ax + dx * travel;
              const py = ay + dy * travel;
              ctx.beginPath();
              ctx.arc(px, py, 1.5, 0, Math.PI * 2);
              ctx.fillStyle = `rgba(${accentRgb}, 0.28)`;
              ctx.fill();
            }
          }
        }
      }

      // 4. Draw nodes & breathing rings
      for (let i = 0; i < nodes.length; i++) {
        const n = nodes[i];
        const nx = n.x + parallaxX * (n.accent ? 0.9 : 0.45);
        const ny = n.y + parallaxY * (n.accent ? 0.9 : 0.45);
        const pulse = 0.5 + 0.5 * Math.sin(tSec * 1.4 + n.phase);

        if (n.accent) {
          ctx.beginPath();
          ctx.arc(nx, ny, n.radius + 3.5 + pulse * 3, 0, Math.PI * 2);
          ctx.strokeStyle = `rgba(${accentRgb}, ${(0.08 + pulse * 0.08).toFixed(3)})`;
          ctx.lineWidth = 1;
          ctx.stroke();
        }

        ctx.beginPath();
        ctx.arc(nx, ny, n.radius, 0, Math.PI * 2);
        ctx.fillStyle = n.accent
          ? `rgba(${accentRgb}, ${(0.24 + pulse * 0.14).toFixed(3)})`
          : `rgba(${inkRgb}, ${(0.12 + pulse * 0.07).toFixed(3)})`;
        ctx.fill();
      }
    };

    const mediaQuery = window.matchMedia
      ? window.matchMedia("(prefers-reduced-motion: reduce)")
      : null;

    const startAnimation = () => {
      if (rafId) return;
      const tick = (now: number) => {
        drawFrame(now);
        rafId = window.requestAnimationFrame(tick);
      };
      rafId = window.requestAnimationFrame(tick);
    };

    const stopAnimation = () => {
      if (rafId) {
        window.cancelAnimationFrame(rafId);
        rafId = 0;
      }
      drawFrame(0);
    };

    drawFrame(0);
    if (!mediaQuery || !mediaQuery.matches) {
      startAnimation();
    }

    const onMotionChange = (e: MediaQueryListEvent) => {
      if (e.matches) {
        stopAnimation();
      } else {
        startAnimation();
      }
    };

    if (mediaQuery && mediaQuery.addEventListener) {
      mediaQuery.addEventListener("change", onMotionChange);
    }

    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      if (mediaQuery && mediaQuery.removeEventListener) {
        mediaQuery.removeEventListener("change", onMotionChange);
      }
      window.removeEventListener("resize", resize);
      window.removeEventListener("mousemove", onMouseMove);
    };
  }, []);

  return (
    <div className="bg-animation-stage" aria-hidden="true">
      <div className="bg-wash bg-wash-1" />
      <div className="bg-wash bg-wash-2" />
      <div className="bg-wash bg-wash-3" />
      <svg
        className="bg-contour-svg"
        viewBox="0 0 1440 900"
        preserveAspectRatio="none"
        aria-hidden="true"
        focusable="false"
      >
        <path
          className="bg-contour-line accent"
          d="M-40,180 C260,95 520,270 840,165 C1120,75 1300,195 1480,125"
        />
        <path
          className="bg-contour-line ink"
          d="M-40,210 C300,130 560,295 880,195 C1160,110 1330,220 1480,160"
        />
        <path
          className="bg-contour-line ochre"
          d="M-40,700 C310,615 580,785 900,670 C1150,580 1320,720 1480,645"
        />
      </svg>
      <canvas ref={canvasRef} className="bg-canvas" aria-hidden="true" />
    </div>
  );
}
