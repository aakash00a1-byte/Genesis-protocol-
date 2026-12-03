/* GENESIS — motion for the cinematic layer.

   Four small behaviours, each one cheap and each one optional:
   the aurora fields, a pointer tilt on the hero, a light that follows the
   pointer across glass surfaces, and a scroll progress line.

   Rules kept from stitch.js: nothing runs under prefers-reduced-motion,
   nothing runs while the tab is hidden, and a missing element is not an error. */
(function () {
    'use strict';

    var reduceQuery = window.matchMedia
        ? window.matchMedia('(prefers-reduced-motion: reduce)')
        : { matches: false, addEventListener: function () {} };

    function reduced() {
        return reduceQuery.matches;
    }

    function raf(fn) {
        return window.requestAnimationFrame(fn);
    }

    /* ---------------------------------------------------------------- *
     * Aurora: build the fields here so no template has to carry them.
     * ---------------------------------------------------------------- */

    function initAurora() {
        if (document.querySelector('.cx-aurora')) return;
        var layer = document.createElement('div');
        layer.className = 'cx-aurora';
        layer.setAttribute('aria-hidden', 'true');
        ['violet', 'cyan', 'gold'].forEach(function (name) {
            var field = document.createElement('div');
            field.className = 'cx-aurora__field cx-aurora__field--' + name;
            layer.appendChild(field);
        });
        document.body.insertBefore(layer, document.body.firstChild);
    }

    function initGrain() {
        if (document.querySelector('.cx-grain')) return;
        var grain = document.createElement('div');
        grain.className = 'cx-grain';
        grain.setAttribute('aria-hidden', 'true');
        document.body.appendChild(grain);
    }

    /* ---------------------------------------------------------------- *
     * Progress: how far through the page the reader is.
     * ---------------------------------------------------------------- */

    function initProgress() {
        var bar = document.querySelector('.cx-progress');
        if (!bar) {
            bar = document.createElement('div');
            bar.className = 'cx-progress';
            bar.setAttribute('aria-hidden', 'true');
            document.body.appendChild(bar);
        }
        if (reduced()) {
            bar.style.display = 'none';
            return;
        }
        var queued = false;
        function paint() {
            queued = false;
            var max = document.documentElement.scrollHeight - window.innerHeight;
            var ratio = max > 0 ? Math.min(1, Math.max(0, window.scrollY / max)) : 0;
            bar.style.width = (ratio * 100).toFixed(2) + '%';
        }
        window.addEventListener('scroll', function () {
            if (queued) return;
            queued = true;
            raf(paint);
        }, { passive: true });
        window.addEventListener('resize', paint, { passive: true });
        paint();
    }

    /* ---------------------------------------------------------------- *
     * Tilt: the hero answers the pointer, within a couple of degrees.
     * ---------------------------------------------------------------- */

    function initTilt() {
        var nodes = Array.prototype.slice.call(document.querySelectorAll('[data-cx-tilt]'));
        if (!nodes.length || reduced()) return;
        var fine = window.matchMedia ? window.matchMedia('(pointer: fine)') : { matches: true };
        if (!fine.matches) return;

        nodes.forEach(function (node) {
            var pending = null;
            node.addEventListener('pointermove', function (event) {
                var rect = node.getBoundingClientRect();
                var x = (event.clientX - rect.left) / rect.width - 0.5;
                var y = (event.clientY - rect.top) / rect.height - 0.5;
                if (pending) return;
                pending = raf(function () {
                    pending = null;
                    node.style.setProperty('--cx-tx', x.toFixed(4));
                    node.style.setProperty('--cx-ty', y.toFixed(4));
                    node.classList.add('is-tilting');
                });
            });
            node.addEventListener('pointerleave', function () {
                node.classList.remove('is-tilting');
                node.style.setProperty('--cx-tx', '0');
                node.style.setProperty('--cx-ty', '0');
            });
        });
    }

    /* ---------------------------------------------------------------- *
     * Magnet: the glass highlight tracks the pointer, nothing else moves.
     * ---------------------------------------------------------------- */

    function initMagnet() {
        var nodes = Array.prototype.slice.call(document.querySelectorAll('[data-cx-magnet]'));
        if (!nodes.length || reduced()) return;
        nodes.forEach(function (node) {
            node.addEventListener('pointermove', function (event) {
                var rect = node.getBoundingClientRect();
                var x = ((event.clientX - rect.left) / rect.width) * 100;
                var y = ((event.clientY - rect.top) / rect.height) * 100;
                node.style.setProperty('--cx-mx', x.toFixed(1) + '%');
                node.style.setProperty('--cx-my', y.toFixed(1) + '%');
            });
        });
    }

    function boot() {
        document.documentElement.classList.add('cx-motion');
        initAurora();
        initGrain();
        initProgress();
        initTilt();
        initMagnet();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
