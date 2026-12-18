'use client';

import { useEffect, useRef } from 'react';

export default function Radar() {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const el = canvas.current!;
    const panel = el.parentElement!;
    const ctx = el.getContext('2d');
    if (!ctx) return;
    const media = matchMedia('(prefers-reduced-motion: reduce)');
    let w = 0, h = 0, frame = 0, x = -1000, y = -1000, px = -1000, py = -1000;
    function draw() {
      frame = 0;
      if (!ctx) return;
      px += (x - px) * .24;
      py += (y - py) * .24;
      ctx.clearRect(0, 0, w, h);
      const cx = w * .79, cy = h * .50;
      const max = Math.min(h * .76, w * .35);
      for (let iy = 5; iy < h; iy += 6) for (let ix = Math.max(6, w * .38); ix < w; ix += 6) {
        const dx = ix - cx, dy = iy - cy;
        const distance = Math.hypot(dx, dy);
        const angle = Math.atan2(dy, dx);
        const ring = Math.pow(Math.max(0, Math.cos(distance * .144 + Math.cos(angle * 2) * .55)), 7);
        const sweep = Math.pow(Math.max(0, Math.cos(angle + .76)), 4);
        const field = Math.max(0, 1 - distance / max) * Math.min(1, (ix - w * .38) / 100);
        const wave = media.matches ? 0 : Math.max(0, 1 - Math.hypot(ix - px, iy - py) / 120);
        const a = Math.min(.97, .15 * field + (ring * .72 + sweep * .19) * field + wave * .82);
        if (a < .045) continue;
        const size = .8 + ring * .6 + wave * 1.5;
        ctx.fillStyle = wave > .23 ? `rgba(230,255,169,${a})` : `rgba(229,213,255,${a})`;
        ctx.fillRect(ix, iy, size, size);
      }
      if (Math.abs(px - x) + Math.abs(py - y) > 1) frame = requestAnimationFrame(draw);
    }
    function resize() {
      const rect = el.getBoundingClientRect();
      w = rect.width; h = rect.height;
      const dpr = Math.min(devicePixelRatio || 1, 2);
      el.width = Math.round(w * dpr); el.height = Math.round(h * dpr);
      ctx?.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (!frame) frame = requestAnimationFrame(draw);
    }
    function move(e: PointerEvent) {
      if (media.matches || e.pointerType !== 'mouse') return;
      const rect = el.getBoundingClientRect();
      x = e.clientX - rect.left; y = e.clientY - rect.top;
      if (px < -100) { px = x; py = y; }
      if (!frame) frame = requestAnimationFrame(draw);
    }
    function leave() { x = y = -1000; if (!frame) frame = requestAnimationFrame(draw); }
    const resizeObserver = new ResizeObserver(resize);
    resizeObserver.observe(el);
    panel.addEventListener('pointermove', move);
    panel.addEventListener('pointerleave', leave);
    media.addEventListener('change', leave);
    return () => {
      resizeObserver.disconnect(); cancelAnimationFrame(frame);
      panel.removeEventListener('pointermove', move); panel.removeEventListener('pointerleave', leave);
      media.removeEventListener('change', leave);
    };
  }, []);
  return <canvas ref={canvas} className="radar" aria-hidden="true" />;
}
