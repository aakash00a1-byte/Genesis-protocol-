/* GENESIS — cinematic layer for the web app.
   The motion language comes from the Stitch design system:
   state 100ms ease-out, surface enter 200ms cubic-bezier(.2,0,0,1),
   surface exit 150ms cubic-bezier(.3,0,1,1).
   Everything here degrades: no animation under prefers-reduced-motion, no
   canvas when the context is unavailable, and the render loop stops when the
   tab is hidden. */
(function () {
    'use strict';

    var reduceQuery = window.matchMedia
        ? window.matchMedia('(prefers-reduced-motion: reduce)')
        : { matches: false, addEventListener: function () {} };

    function prefersReducedMotion() {
        return reduceQuery.matches;
    }

    /* ---------------------------------------------------------------- *
     * The void: a slow scientific particle field behind the shell.
     * ---------------------------------------------------------------- */

    function initVoid() {
        var canvas = document.querySelector('.gx-void');
        if (!canvas) return;

        var ctx = canvas.getContext('2d');
        if (!ctx) {
            canvas.remove();
            return;
        }

        var dpr = Math.min(window.devicePixelRatio || 1, 2);
        var particles = [];
        var running = false;
        var raf = 0;

        function size() {
            var w = window.innerWidth;
            var h = window.innerHeight;
            canvas.width = Math.floor(w * dpr);
            canvas.height = Math.floor(h * dpr);
            canvas.style.width = w + 'px';
            canvas.style.height = h + 'px';
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            seed(w, h);
        }

        function seed(w, h) {
            // Fewer particles on small screens, and none when motion is off.
            var target = prefersReducedMotion() ? 0 : Math.min(110, Math.round((w * h) / 26000));
            particles = [];
            for (var i = 0; i < target; i += 1) {
                particles.push({
                    x: Math.random() * w,
                    y: Math.random() * h,
                    vx: (Math.random() - 0.5) * 0.16,
                    vy: (Math.random() - 0.5) * 0.16,
                    r: Math.random() * 1.4 + 0.5
                });
            }
        }

        function paintStatic() {
            var w = window.innerWidth;
            var h = window.innerHeight;
            ctx.clearRect(0, 0, w, h);
            // A calm, deterministic field: no motion, still scientific.
            var step = Math.max(56, Math.round(w / 18));
            ctx.fillStyle = 'rgba(168, 85, 247, 0.28)';
            for (var x = step / 2; x < w; x += step) {
                for (var y = step / 2; y < h; y += step) {
                    ctx.beginPath();
                    ctx.arc(x, y, 0.9, 0, Math.PI * 2);
                    ctx.fill();
                }
            }
        }

        function frame() {
            var w = window.innerWidth;
            var h = window.innerHeight;
            ctx.clearRect(0, 0, w, h);

            for (var i = 0; i < particles.length; i += 1) {
                var p = particles[i];
                p.x += p.vx;
                p.y += p.vy;
                if (p.x < -10) p.x = w + 10;
                if (p.x > w + 10) p.x = -10;
                if (p.y < -10) p.y = h + 10;
                if (p.y > h + 10) p.y = -10;

                ctx.beginPath();
                ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
                ctx.fillStyle = 'rgba(245, 243, 255, 0.5)';
                ctx.fill();
            }

            // Lattice links: only nearby pairs, capped so the cost stays flat.
            var links = 0;
            for (var a = 0; a < particles.length && links < 70; a += 1) {
                for (var b = a + 1; b < particles.length && links < 70; b += 1) {
                    var dx = particles[a].x - particles[b].x;
                    var dy = particles[a].y - particles[b].y;
                    var d2 = dx * dx + dy * dy;
                    if (d2 < 15000) {
                        var alpha = 0.12 * (1 - d2 / 15000);
                        ctx.strokeStyle = 'rgba(168, 85, 247, ' + alpha.toFixed(3) + ')';
                        ctx.lineWidth = 0.6;
                        ctx.beginPath();
                        ctx.moveTo(particles[a].x, particles[a].y);
                        ctx.lineTo(particles[b].x, particles[b].y);
                        ctx.stroke();
                        links += 1;
                    }
                }
            }

            raf = window.requestAnimationFrame(frame);
        }

        function start() {
            if (running || prefersReducedMotion()) return;
            running = true;
            raf = window.requestAnimationFrame(frame);
        }

        function stop() {
            running = false;
            if (raf) window.cancelAnimationFrame(raf);
            raf = 0;
        }

        function render() {
            if (prefersReducedMotion()) {
                stop();
                paintStatic();
                return;
            }
            start();
        }

        size();
        render();

        var resizeTimer = 0;
        window.addEventListener('resize', function () {
            window.clearTimeout(resizeTimer);
            resizeTimer = window.setTimeout(function () {
                size();
                render();
            }, 180);
        });

        document.addEventListener('visibilitychange', function () {
            if (document.hidden) {
                stop();
            } else {
                render();
            }
        });

        if (reduceQuery.addEventListener) {
            reduceQuery.addEventListener('change', render);
        } else if (reduceQuery.addListener) {
            reduceQuery.addListener(render);
        }
    }

    /* ---------------------------------------------------------------- *
     * Reveal: surfaces enter as they scroll into view.
     * ---------------------------------------------------------------- */

    function initReveal() {
        var nodes = Array.prototype.slice.call(document.querySelectorAll('[data-gx-reveal]'));
        if (!nodes.length) return;

        // Without the class, [data-gx-reveal] is plain visible markup.
        document.documentElement.classList.add('gx-motion');

        if (prefersReducedMotion() || !('IntersectionObserver' in window)) {
            nodes.forEach(function (n) { n.classList.add('is-visible'); });
            return;
        }

        var observer = new IntersectionObserver(function (entries) {
            entries.forEach(function (entry) {
                if (!entry.isIntersecting) return;
                var el = entry.target;
                var delay = parseInt(el.getAttribute('data-gx-delay') || '0', 10);
                window.setTimeout(function () {
                    el.classList.add('is-visible');
                }, Math.max(0, Math.min(delay, 400)));
                observer.unobserve(el);
            });
        }, { rootMargin: '0px 0px -8% 0px', threshold: 0.08 });

        nodes.forEach(function (n) { observer.observe(n); });
    }

    /* ---------------------------------------------------------------- *
     * Rail: the mobile drawer, keyboard and scrim aware.
     * ---------------------------------------------------------------- */

    function initRail() {
        var rail = document.getElementById('gxRail');
        var scrim = document.getElementById('gxScrim');
        var toggle = document.querySelector('[data-gx-rail-toggle]');
        if (!rail || !scrim) return;

        function setOpen(open) {
            rail.classList.toggle('is-open', open);
            scrim.classList.toggle('is-open', open);
            if (toggle) toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
            if (open) {
                var first = rail.querySelector('.gx-nav__link');
                if (first) first.focus({ preventScroll: true });
            }
        }

        if (toggle) {
            toggle.addEventListener('click', function () {
                setOpen(!rail.classList.contains('is-open'));
            });
        }
        scrim.addEventListener('click', function () { setOpen(false); });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') setOpen(false);
        });
        rail.addEventListener('click', function (e) {
            if (e.target.closest('a')) setOpen(false);
        });
        window.addEventListener('resize', function () {
            if (window.innerWidth > 900) setOpen(false);
        });
    }

    /* ---------------------------------------------------------------- *
     * Helpers shared with the page scripts. No fabricated values.
     * ---------------------------------------------------------------- */

    function esc(value) {
        var d = document.createElement('div');
        d.textContent = value == null ? '' : String(value);
        return d.innerHTML;
    }

    async function fetchJSON(url, options) {
        var res = await fetch(url, Object.assign({
            headers: { 'Accept': 'application/json' },
            credentials: 'same-origin'
        }, options || {}));
        var data = null;
        try {
            data = await res.json();
        } catch (e) {
            data = null;
        }
        return { ok: res.ok, status: res.status, data: data };
    }

    /* Provenance for a telemetry value: live, historical, or unavailable. */
    function provenance(value) {
        if (value === null || value === undefined || value === '') return 'unavailable';
        return 'live';
    }

    function badge(kind, text) {
        var label = text || kind;
        return '<span class="gx-badge gx-badge--' + esc(kind) + '">' +
            '<span class="gx-badge__dot" aria-hidden="true"></span>' + esc(label) + '</span>';
    }

    window.GX = {
        esc: esc,
        fetchJSON: fetchJSON,
        provenance: provenance,
        badge: badge,
        prefersReducedMotion: prefersReducedMotion
    };

    function boot() {
        initVoid();
        initReveal();
        initRail();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
