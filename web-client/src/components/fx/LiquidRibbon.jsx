import React, { useEffect, useRef } from 'react';
/**
 * LiquidRibbon: silk-like fluid that drifts across a colour field and swells
 * toward the pointer. Decorative, drawn on one canvas.
 *
 * Text sits on top of this, so the palettes are built around contrast rather
 * than taste alone. On cobalt the text is white and on the left, so the fluid is
 * darker than the field there and only turns bright on the right, behind the
 * picture. On coral the text is ink, so every stop is lighter than the field.
 */
const PALETTES = {
    cobalt: [
        [[0, '#1a1fb4', .75], [.42, '#4a1fe0', .8], [.68, '#8a5bff', .85], [1, '#ff9ad5', .9]],
        [[0, '#1721a8', .7], [.46, '#1b46e6', .75], [.72, '#38c6ff', .8], [1, '#b9f3ff', .85]],
        [[0, '#2a16b0', .6], [.5, '#5a2bea', .7], [.76, '#ff7552', .85], [1, '#ffc2a8', .85]],
        [[0, '#1a2bc4', .6], [.5, '#2b5cf5', .6], [.78, '#9fb4ff', .7], [1, '#ffffff', .75]],
    ],
    coral: [
        [[0, '#ff9177', .7], [.5, '#ffb08f', .8], [1, '#ffd0a6', .9]],
        [[0, '#ff8a86', .6], [.55, '#ff9fb4', .8], [1, '#ffc3e4', .9]],
        [[0, '#ffa27a', .5], [.6, '#ffc58c', .7], [1, '#fff0d8', .85]],
    ],
};
const STEPS = 72;
const STRANDS = 9;
const smooth = (x) => x * x * (3 - 2 * x);

/** `flow` is where the fluid enters and leaves, as fractions of the height. */
const LiquidRibbon = ({ className = '', palette = 'cobalt', flow = [.94, .3], flowSmall = [.86, .68] }) => {
    const canvasRef = useRef(null);
    const [from, to] = flow;
    const [fromSmall, toSmall] = flowSmall;
    useEffect(() => {
        const canvas = canvasRef.current;
        const ctx = canvas?.getContext('2d');
        if (!ctx)
            return;
        const ribbons = PALETTES[palette];
        const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        const pointer = { x: 0, y: 0, tx: 0, ty: 0, energy: 0 };
        let w = 0;
        let h = 0;
        let raf = 0;
        let visible = true;

        const draw = (t) => {
            ctx.clearRect(0, 0, w, h);
            const small = w < 760;
            const [start, end] = small ? [fromSmall, toSmall] : [from, to];
            const amp = Math.min(h * .13, 120);
            const reach = Math.min(w * .22, 260);
            pointer.x += (pointer.tx - pointer.x) * .09;
            pointer.y += (pointer.ty - pointer.y) * .09;
            pointer.energy *= .975;

            ribbons.forEach((stops, i) => {
                const phase = i * 1.55;
                const width = amp * (small ? .62 : 1) * (1 - i * .1);
                const mid = [];
                const half = [];
                for (let s = 0; s <= STEPS; s++) {
                    const u = s / STEPS;
                    const x = u * w;
                    let y = h * (start + (end - start) * smooth(u))
                        + (i - (ribbons.length - 1) / 2) * amp * .34
                        + amp * (.62 * Math.sin(u * 5.6 + t * .00034 + phase)
                            + .3 * Math.sin(u * 11.5 - t * .00047 + phase * 1.7)
                            + .1 * Math.sin(u * 21 + t * .00073 + phase));
                    // The pointer bends the fluid toward itself and thickens it.
                    const near = pointer.energy * Math.exp(-(((x - pointer.x) / reach) ** 2) - ((y - pointer.y) / (reach * .9)) ** 2);
                    y += (pointer.y - y) * near * .5;
                    mid.push(y);
                    // Signed on purpose: where it crosses zero the ribbon turns over.
                    half.push(width * (.3 + .7 * Math.sin(u * 6.4 - t * .00041 + phase * 2.1)) * (1 + near * .9));
                }

                // Sliding the gradient is what makes the colour shimmer.
                const slide = Math.sin(t * .00021 + phase) * w * .07;
                const paint = ctx.createLinearGradient(slide, 0, w + slide, 0);
                stops.forEach(([at, colour, alpha]) => paint.addColorStop(at, colour + Math.round(alpha * 255).toString(16).padStart(2, '0')));
                ctx.fillStyle = paint;
                ctx.strokeStyle = paint;

                ctx.beginPath();
                for (let s = 0; s <= STEPS; s++)
                    ctx.lineTo((s / STEPS) * w, mid[s] - half[s]);
                for (let s = STEPS; s >= 0; s--)
                    ctx.lineTo((s / STEPS) * w, mid[s] + half[s]);
                ctx.globalAlpha = .62;
                ctx.fill();

                // Fine threads across the width give it the sheen of silk.
                ctx.globalAlpha = .8;
                ctx.lineWidth = 1.1;
                for (let k = 0; k <= STRANDS; k++) {
                    const across = (k / STRANDS) * 2 - 1;
                    ctx.beginPath();
                    for (let s = 0; s <= STEPS; s++)
                        ctx.lineTo((s / STEPS) * w, mid[s] + half[s] * across);
                    ctx.stroke();
                }
                ctx.globalAlpha = 1;
            });
        };

        const loop = (t) => {
            draw(t);
            raf = requestAnimationFrame(loop);
        };
        // Runs only while it can be seen: off screen or in a background tab it
        // costs nothing, which matters on the laptops this product runs on.
        const sync = () => {
            cancelAnimationFrame(raf);
            if (visible && !document.hidden && !still)
                raf = requestAnimationFrame(loop);
        };
        const resize = () => {
            const box = canvas.getBoundingClientRect();
            const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
            w = box.width;
            h = box.height;
            canvas.width = Math.max(1, Math.round(w * dpr));
            canvas.height = Math.max(1, Math.round(h * dpr));
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            // Resizing clears the canvas, so repaint now rather than flash.
            draw(still ? 9000 : performance.now());
        };
        const onMove = (event) => {
            const box = canvas.getBoundingClientRect();
            pointer.tx = event.clientX - box.left;
            pointer.ty = event.clientY - box.top;
            if (pointer.energy < .02) {
                pointer.x = pointer.tx;
                pointer.y = pointer.ty;
            }
            pointer.energy = Math.min(1, pointer.energy + .06);
        };

        const sizes = new ResizeObserver(resize);
        const views = new IntersectionObserver(([entry]) => {
            visible = entry.isIntersecting;
            sync();
        });
        sizes.observe(canvas);
        views.observe(canvas);
        document.addEventListener('visibilitychange', sync);
        if (!still)
            addEventListener('pointermove', onMove, { passive: true });
        return () => {
            cancelAnimationFrame(raf);
            sizes.disconnect();
            views.disconnect();
            document.removeEventListener('visibilitychange', sync);
            removeEventListener('pointermove', onMove);
        };
    }, [palette, from, to, fromSmall, toSmall]);
    return <canvas ref={canvasRef} className={`pointer-events-none absolute inset-0 h-full w-full ${className}`} aria-hidden="true"/>;
};
export default LiquidRibbon;
