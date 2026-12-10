/* Holo 2050 — core schematic (phase 1).
   Draws the absorber core, the sangh ring of agents and the immune shell rings.
   It is a schematic, not telemetry: the page labels it as such and never reads
   an endpoint to claim a live count it cannot verify. Motion stops when the tab
   is hidden or the user prefers reduced motion. */
(function () {
    'use strict';

    var canvases = Array.prototype.slice.call(
        document.querySelectorAll('canvas[data-holo-core]')
    );
    if (!canvases.length) return;

    var reduced = window.matchMedia
        && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var frame = null;
    var phase = 0;

    function ring(ctx, cx, cy, r, alpha, dash) {
        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        ctx.setLineDash(dash || []);
        ctx.strokeStyle = 'rgba(120,190,255,' + alpha + ')';
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.setLineDash([]);
    }

    function draw(canvas) {
        var ctx = canvas.getContext('2d');
        if (!ctx) return;

        var dpr = Math.min(window.devicePixelRatio || 1, 2);
        var width = canvas.clientWidth || 320;
        var height = canvas.clientHeight || 220;
        if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
            canvas.width = Math.round(width * dpr);
            canvas.height = Math.round(height * dpr);
        }
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, width, height);

        var cx = width / 2;
        var cy = height / 2;
        var base = Math.min(width, height);

        ring(ctx, cx, cy, base * 0.42, 0.10);
        ring(ctx, cx, cy, base * 0.32, 0.16, [2, 6]);
        ring(ctx, cx, cy, base * 0.22, 0.22);

        for (var i = 0; i < 12; i++) {
            var t = (i / 12) * Math.PI * 2 - Math.PI / 2;
            var x = cx + Math.cos(t) * base * 0.32;
            var y = cy + Math.sin(t) * base * 0.32;
            ctx.beginPath();
            ctx.moveTo(x, y);
            ctx.lineTo(cx, cy);
            ctx.strokeStyle = 'rgba(53,224,200,0.10)';
            ctx.stroke();
            ctx.beginPath();
            ctx.arc(x, y, 2.6, 0, Math.PI * 2);
            ctx.fillStyle = i < 4 ? 'rgba(53,224,200,0.9)' : 'rgba(53,224,200,0.35)';
            ctx.fill();
        }

        var pulse = reduced ? 0 : Math.sin(phase) * 0.10;
        var glow = ctx.createRadialGradient(cx, cy, 2, cx, cy, base * 0.19);
        glow.addColorStop(0, 'rgba(255,179,71,' + (0.55 + pulse) + ')');
        glow.addColorStop(0.5, 'rgba(255,122,24,0.18)');
        glow.addColorStop(1, 'rgba(255,122,24,0)');
        ctx.beginPath();
        ctx.arc(cx, cy, base * 0.19, 0, Math.PI * 2);
        ctx.fillStyle = glow;
        ctx.fill();

        ctx.beginPath();
        ctx.arc(cx, cy, base * 0.055, 0, Math.PI * 2);
        ctx.strokeStyle = 'rgba(255,179,71,0.85)';
        ctx.stroke();
    }

    function drawAll() {
        canvases.forEach(draw);
    }

    function loop() {
        if (document.hidden || reduced) {
            frame = null;
            return;
        }
        phase += 0.02;
        drawAll();
        frame = window.requestAnimationFrame(loop);
    }

    function start() {
        drawAll();
        if (!reduced && frame === null) frame = window.requestAnimationFrame(loop);
    }

    window.addEventListener('resize', drawAll);
    document.addEventListener('visibilitychange', function () {
        if (document.hidden) {
            if (frame !== null) {
                window.cancelAnimationFrame(frame);
                frame = null;
            }
        } else if (frame === null) {
            start();
        }
    });

    start();
    document.documentElement.dataset.holoCore = 'mounted';
})();
