/* Holographic scenes for [data-scene] heroes.
 *
 * The shared hero partial emits a canvas and a scene name; this file is what
 * actually paints it. It is one file on purpose: the old shell had a separate
 * "holo", "cinematic" and "holo-data" script that each drew something and none
 * of them agreed, and the rewrite deleted all three, leaving an empty black
 * rectangle behind.
 *
 * Honesty rules:
 *   - a scene is decoration and says so until a data source answers;
 *   - with `data-holo-source` the chip reports how many records were read, and
 *     a failed read says "unreachable" instead of guessing;
 *   - `prefers-reduced-motion` draws one static frame and never starts a loop.
 */
(function () {
  'use strict';

  var reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  var root = document.documentElement;
  var css = getComputedStyle(root);
  var C = {
    accent: (css.getPropertyValue('--accent') || '#c6ff3d').trim(),
    cyan: (css.getPropertyValue('--holo-cyan') || '#6cc6ff').trim(),
    violet: (css.getPropertyValue('--holo-violet') || '#b478ff').trim(),
    dim: 'rgba(233, 242, 236, 0.35)'
  };

  function rgba(hex, a) {
    var h = (hex || '').replace('#', '');
    if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
    var n = parseInt(h, 16);
    if (isNaN(n)) return 'rgba(198, 255, 61, ' + a + ')';
    return 'rgba(' + ((n >> 16) & 255) + ',' + ((n >> 8) & 255) + ',' + (n & 255) + ',' + a + ')';
  }

  function fit(canvas) {
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    var box = canvas.getBoundingClientRect();
    var w = Math.max(1, Math.round(box.width));
    var h = Math.max(1, Math.round(box.height));
    if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
      canvas.width = w * dpr;
      canvas.height = h * dpr;
    }
    var ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx: ctx, w: w, h: h };
  }

  /* A tiny deterministic PRNG, so a constellation is the same shape on every
     frame instead of flickering into a new one each second. */
  function rng(seed) {
    var s = seed >>> 0;
    return function () {
      s = (s * 1664525 + 1013904223) >>> 0;
      return s / 4294967296;
    };
  }

  var SCENES = {
    rings: function (ctx, w, h, t, k) {
      var cx = w / 2, cy = h / 2, max = Math.min(w, h) * 0.44;
      for (var i = 1; i <= 5; i++) {
        var r = max * (i / 5);
        var start = t * (0.0004 + i * 0.00012) + i;
        ctx.beginPath();
        ctx.arc(cx, cy, r, start, start + Math.PI * (1.15 + 0.1 * k));
        ctx.strokeStyle = rgba(i % 2 ? C.accent : C.cyan, 0.12 + 0.3 * k);
        ctx.lineWidth = i === 3 ? 1.8 : 1;
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.arc(cx, cy, max * 0.14, 0, Math.PI * 2);
      ctx.fillStyle = rgba(C.accent, 0.10 + 0.18 * k);
      ctx.fill();
    },

    orbit: function (ctx, w, h, t, k) {
      var cx = w / 2, cy = h / 2;
      for (var i = 1; i <= 3; i++) {
        ctx.beginPath();
        ctx.ellipse(cx, cy, (w * 0.40) * (i / 3), (h * 0.36) * (i / 3), 0.35, 0, Math.PI * 2);
        ctx.strokeStyle = rgba(i === 2 ? C.accent : C.cyan, 0.16 + 0.16 * i * k);
        ctx.lineWidth = i === 2 ? 1.4 : 1;
        ctx.stroke();
      }
      // tick ring, so the scene reads as an instrument and not a smudge
      for (var d = 0; d < 48; d++) {
        var a0 = (d / 48) * Math.PI * 2;
        var r0 = Math.min(w, h) * 0.46, r1 = r0 - (d % 4 === 0 ? 7 : 3);
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(a0) * r0, cy + Math.sin(a0) * r0);
        ctx.lineTo(cx + Math.cos(a0) * r1, cy + Math.sin(a0) * r1);
        ctx.strokeStyle = rgba(C.dim, d % 4 === 0 ? 0.35 : 0.18);
        ctx.stroke();
      }
      var core = ctx.createRadialGradient(cx, cy, 0, cx, cy, 22 + 8 * k);
      core.addColorStop(0, rgba(C.accent, 0.7));
      core.addColorStop(1, rgba(C.accent, 0));
      ctx.fillStyle = core;
      ctx.beginPath();
      ctx.arc(cx, cy, 22 + 8 * k, 0, Math.PI * 2);
      ctx.fill();
      ctx.beginPath();
      ctx.arc(cx, cy, 4 + 2 * k, 0, Math.PI * 2);
      ctx.fillStyle = rgba(C.accent, 0.95);
      ctx.fill();
      for (var j = 1; j <= 3; j++) {
        var a = t * (0.0006 + j * 0.0004) + j;
        var x = cx + Math.cos(a) * (w * 0.40) * (j / 3);
        var y = cy + Math.sin(a) * (h * 0.36) * (j / 3);
        var hue = j % 2 ? C.accent : C.violet;
        var halo = ctx.createRadialGradient(x, y, 0, x, y, 12);
        halo.addColorStop(0, rgba(hue, 0.55));
        halo.addColorStop(1, rgba(hue, 0));
        ctx.fillStyle = halo;
        ctx.beginPath();
        ctx.arc(x, y, 12, 0, Math.PI * 2);
        ctx.fill();
        ctx.beginPath();
        ctx.arc(x, y, 3, 0, Math.PI * 2);
        ctx.fillStyle = rgba(hue, 0.95);
        ctx.fill();
      }
    },

    /* A real 3D wireframe sphere: latitude and longitude circles projected
       through a rotating camera, split into a dim back half and a lit front
       half, with a scanning band and orbiting nodes. This is the scene that
       gives the hero depth instead of a flat ring. */
    lattice: function (ctx, w, h, t, k) {
      var cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.37;
      var ry = t * 0.00021, rx = -0.38 + Math.sin(t * 0.00012) * 0.09;
      var cosY = Math.cos(ry), sinY = Math.sin(ry);
      var cosX = Math.cos(rx), sinX = Math.sin(rx);

      function project(x, y, z) {
        var x1 = x * cosY + z * sinY;
        var z1 = -x * sinY + z * cosY;
        var y1 = y * cosX - z1 * sinX;
        var z2 = y * sinX + z1 * cosX;
        var persp = 2.5 / (2.5 + z2);
        return { x: cx + x1 * persp * R, y: cy + y1 * persp * R, z: z2 };
      }

      function stroke(points, colour, alpha, width) {
        if (points.length < 2) return;
        ctx.beginPath();
        ctx.moveTo(points[0].x, points[0].y);
        for (var i = 1; i < points.length; i++) ctx.lineTo(points[i].x, points[i].y);
        ctx.strokeStyle = rgba(colour, alpha);
        ctx.lineWidth = width;
        ctx.stroke();
      }

      /* One closed curve, split where it passes behind the sphere so the back
         half reads as distance rather than as a second, wrong ring. */
      function circle(pointAt, samples, colour, alpha, width) {
        var front = [], back = [];
        for (var i = 0; i <= samples; i++) {
          var p = pointAt((i / samples) * Math.PI * 2);
          (p.z <= 0 ? front : back).push(p);
        }
        stroke(back, colour, alpha * 0.34, width);
        stroke(front, colour, alpha, width);
      }

      var halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.5);
      halo.addColorStop(0, rgba(C.cyan, 0.10 + 0.10 * k));
      halo.addColorStop(1, rgba(C.cyan, 0));
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 1.5, 0, Math.PI * 2);
      ctx.fill();

      // latitudes
      for (var la = -60; la <= 60; la += 30) {
        (function (latDeg) {
          var lat = latDeg * Math.PI / 180, r = Math.cos(lat), yy = Math.sin(lat);
          circle(function (a) { return project(Math.cos(a) * r, yy, Math.sin(a) * r); },
            64, latDeg === 0 ? C.accent : C.cyan, latDeg === 0 ? 0.5 : 0.22, latDeg === 0 ? 1.6 : 1);
        })(la);
      }

      // longitudes
      for (var lo = 0; lo < 180; lo += 30) {
        (function (lonDeg) {
          var lon = lonDeg * Math.PI / 180, cl = Math.cos(lon), sl = Math.sin(lon);
          circle(function (a) {
            return project(Math.sin(a) * cl, Math.cos(a), Math.sin(a) * sl);
          }, 64, C.cyan, 0.2, 1);
        })(lo);
      }

      // scanning band: the one bright latitude that travels up and down
      var bandLat = Math.sin(t * 0.00055) * 0.85;
      var bandR = Math.cos(Math.asin(bandLat));
      circle(function (a) {
        return project(Math.cos(a) * bandR, bandLat, Math.sin(a) * bandR);
      }, 64, C.accent, 0.55 + 0.25 * k, 1.6);

      // nodes pinned to the surface, brighter when they face the camera
      var nodes = [
        [0.62, 0.35, 0.70], [-0.55, 0.55, 0.62], [0.20, -0.78, 0.59],
        [-0.72, -0.18, 0.67], [0.80, -0.30, -0.52], [-0.30, 0.86, -0.41],
        [0.15, 0.20, 0.97], [-0.85, 0.10, 0.52]
      ];
      for (var n = 0; n < nodes.length; n++) {
        var v = nodes[n];
        var len = Math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) || 1;
        var p = project(v[0] / len, v[1] / len, v[2] / len);
        var front = p.z <= 0;
        var hue = n % 3 === 0 ? C.accent : C.violet;
        var pulse = 0.6 + 0.4 * Math.sin(t * 0.0016 + n);
        var rad = front ? 9 + 2 * pulse : 5;
        var glow = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, rad);
        glow.addColorStop(0, rgba(hue, front ? 0.5 * pulse : 0.18));
        glow.addColorStop(1, rgba(hue, 0));
        ctx.fillStyle = glow;
        ctx.beginPath();
        ctx.arc(p.x, p.y, rad, 0, Math.PI * 2);
        ctx.fill();
        ctx.beginPath();
        ctx.arc(p.x, p.y, front ? 2.2 : 1.4, 0, Math.PI * 2);
        ctx.fillStyle = rgba(hue, front ? 0.95 : 0.4);
        ctx.fill();
      }
    },

    wave: function (ctx, w, h, t, k) {
      for (var s = 0; s < 3; s++) {
        ctx.beginPath();
        for (var x = 0; x <= w; x += 4) {
          var y = h / 2 + Math.sin(x * 0.018 + t * (0.0012 + s * 0.0006) + s) * (h * 0.18) * (0.5 + k * 0.6);
          if (x === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        }
        ctx.strokeStyle = [rgba(C.accent, 0.75), rgba(C.cyan, 0.5), rgba(C.violet, 0.35)][s];
        ctx.lineWidth = s === 0 ? 1.8 : 1;
        ctx.stroke();
      }
    },

    timeline: function (ctx, w, h, t, k) {
      var y = h * 0.62, pad = w * 0.08;
      ctx.strokeStyle = rgba(C.dim, 0.5);
      ctx.beginPath();
      ctx.moveTo(pad, y);
      ctx.lineTo(w - pad, y);
      ctx.stroke();
      var steps = 14;
      for (var i = 0; i <= steps; i++) {
        var x = pad + (w - 2 * pad) * (i / steps);
        ctx.beginPath();
        ctx.moveTo(x, y - 5);
        ctx.lineTo(x, y + 5);
        ctx.strokeStyle = rgba(C.dim, 0.4);
        ctx.stroke();
      }
      var p = ((t * 0.00016) % 1) * (w - 2 * pad) + pad;
      ctx.beginPath();
      ctx.moveTo(p, y - h * 0.28);
      ctx.lineTo(p, y + 10);
      ctx.strokeStyle = rgba(C.accent, 0.8);
      ctx.lineWidth = 1.5;
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(p, y - h * 0.28, 3.5, 0, Math.PI * 2);
      ctx.fillStyle = rgba(C.accent, 0.95);
      ctx.fill();
      for (var d = 0; d < 6; d++) {
        var dx = pad + (w - 2 * pad) * ((d * 0.17 + 0.1) % 1);
        var dh = h * (0.06 + ((d * 37) % 10) / 100) * (0.5 + k);
        ctx.fillStyle = rgba(C.cyan, 0.35);
        ctx.fillRect(dx - 1.5, y - 16 - dh, 3, dh);
      }
    },

    mesh: function (ctx, w, h, t, k) {
      var cols = 12, rows = 6, gx = w / (cols - 1), gy = h / (rows - 1);
      for (var r = 0; r < rows; r++) {
        for (var c = 0; c < cols; c++) {
          var x = c * gx, y = r * gy;
          var z = Math.sin(c * 0.7 + t * 0.001) * Math.cos(r * 0.9 + t * 0.0008);
          y += z * 7 * (0.4 + k);
          ctx.beginPath();
          ctx.arc(x, y, 1.4, 0, Math.PI * 2);
          ctx.fillStyle = rgba(C.accent, 0.25 + 0.35 * Math.abs(z));
          ctx.fill();
          if (c < cols - 1) {
            ctx.beginPath();
            ctx.moveTo(x, y);
            ctx.lineTo(x + gx, y + Math.sin((c + 1) * 0.7 + t * 0.001) * 7 * (0.4 + k));
            ctx.strokeStyle = rgba(C.cyan, 0.14);
            ctx.stroke();
          }
        }
      }
    },

    grid: function (ctx, w, h, t, k) {
      var horizon = h * 0.42;
      ctx.strokeStyle = rgba(C.accent, 0.26 + 0.16 * k);
      ctx.lineWidth = 1;
      for (var i = -6; i <= 6; i++) {
        ctx.beginPath();
        ctx.moveTo(w / 2 + i * (w * 0.03), horizon);
        ctx.lineTo(w / 2 + i * (w * 0.30), h);
        ctx.stroke();
      }
      var shift = (t * 0.00025) % 1;
      for (var j = 0; j < 9; j++) {
        var f = (j + shift) / 9;
        var y = horizon + Math.pow(f, 2.4) * (h - horizon);
        ctx.beginPath();
        ctx.moveTo(0, y);
        ctx.lineTo(w, y);
        ctx.strokeStyle = rgba(C.cyan, 0.06 + 0.18 * f);
        ctx.stroke();
      }
      var g = ctx.createLinearGradient(0, horizon - 24, 0, horizon + 4);
      g.addColorStop(0, 'rgba(0,0,0,0)');
      g.addColorStop(1, rgba(C.accent, 0.18));
      ctx.fillStyle = g;
      ctx.fillRect(0, horizon - 24, w, 28);
    },

    cube: function (ctx, w, h, t, k) {
      var s = Math.min(w, h) * 0.24, cx = w / 2, cy = h / 2;
      var a = t * 0.0005, b = t * 0.00031;
      var pts = [];
      for (var i = 0; i < 8; i++) {
        var x = (i & 1 ? 1 : -1) * s, y = (i & 2 ? 1 : -1) * s, z = (i & 4 ? 1 : -1) * s;
        var x1 = x * Math.cos(a) - z * Math.sin(a);
        var z1 = x * Math.sin(a) + z * Math.cos(a);
        var y1 = y * Math.cos(b) - z1 * Math.sin(b);
        var z2 = y * Math.sin(b) + z1 * Math.cos(b);
        var p = 1.6 / (1.6 + z2 / s);
        pts.push([cx + x1 * p, cy + y1 * p]);
      }
      var edges = [[0,1],[0,2],[0,4],[1,3],[1,5],[2,3],[2,6],[3,7],[4,5],[4,6],[5,7],[6,7]];
      ctx.strokeStyle = rgba(C.accent, 0.32 + 0.4 * k);
      ctx.lineWidth = 1.2;
      edges.forEach(function (e) {
        ctx.beginPath();
        ctx.moveTo(pts[e[0]][0], pts[e[0]][1]);
        ctx.lineTo(pts[e[1]][0], pts[e[1]][1]);
        ctx.stroke();
      });
      pts.forEach(function (p) {
        ctx.beginPath();
        ctx.arc(p[0], p[1], 1.8, 0, Math.PI * 2);
        ctx.fillStyle = rgba(C.cyan, 0.8);
        ctx.fill();
      });
    },

    stream: function (ctx, w, h, t, k) {
      var rand = rng(7), cols = 16;
      for (var i = 0; i < cols; i++) {
        var x = (i + 0.5) * (w / cols);
        var speed = 0.02 + rand() * 0.05;
        var len = 12 + rand() * 46 * (0.5 + k);
        var y = ((t * speed + rand() * h) % (h + len)) - len;
        var g = ctx.createLinearGradient(0, y, 0, y + len);
        g.addColorStop(0, 'rgba(0,0,0,0)');
        g.addColorStop(0.6, rgba(i % 3 ? C.accent : C.cyan, 0.5));
        g.addColorStop(1, 'rgba(0,0,0,0)');
        ctx.fillStyle = g;
        ctx.fillRect(x - 1, y, 2, len);
      }
    },

    graph: function (ctx, w, h, t, k) {
      var rand = rng(19), nodes = [];
      for (var i = 0; i < 11; i++) {
        nodes.push([w * (0.14 + rand() * 0.72), h * (0.16 + rand() * 0.68)]);
      }
      ctx.lineWidth = 1;
      for (var a = 0; a < nodes.length; a++) {
        for (var b = a + 1; b < nodes.length; b++) {
          var dx = nodes[a][0] - nodes[b][0], dy = nodes[a][1] - nodes[b][1];
          var d = Math.sqrt(dx * dx + dy * dy);
          if (d > Math.min(w, h) * 0.34) continue;
          ctx.beginPath();
          ctx.moveTo(nodes[a][0], nodes[a][1]);
          ctx.lineTo(nodes[b][0], nodes[b][1]);
          ctx.strokeStyle = rgba(C.cyan, 0.26);
          ctx.stroke();
        }
      }
      nodes.forEach(function (n, i) {
        var pulse = 0.5 + 0.5 * Math.sin(t * 0.0016 + i);
        ctx.beginPath();
        ctx.arc(n[0], n[1], 2 + pulse * 1.6 * (0.5 + k), 0, Math.PI * 2);
        ctx.fillStyle = rgba(i % 4 === 0 ? C.accent : C.cyan, 0.45 + 0.4 * pulse);
        ctx.fill();
      });
    },

    constellation: function (ctx, w, h, t, k) {
      var rand = rng(31), pts = [];
      for (var i = 0; i < 42; i++) pts.push([rand() * w, rand() * h, rand()]);
      pts.forEach(function (p, i) {
        var tw = 0.35 + 0.65 * Math.abs(Math.sin(t * 0.0009 + i));
        ctx.beginPath();
        ctx.arc(p[0], p[1], p[2] * 1.6 + 0.5, 0, Math.PI * 2);
        ctx.fillStyle = rgba(i % 7 === 0 ? C.violet : C.accent, 0.15 + 0.6 * tw * (0.4 + k));
        ctx.fill();
      });
      ctx.strokeStyle = rgba(C.accent, 0.18);
      for (var j = 0; j < pts.length - 1; j++) {
        if (pts[j][2] < 0.55) continue;
        ctx.beginPath();
        ctx.moveTo(pts[j][0], pts[j][1]);
        ctx.lineTo(pts[j + 1][0], pts[j + 1][1]);
        ctx.stroke();
      }
    }
  };

  function countOf(payload) {
    if (Array.isArray(payload)) return payload.length;
    if (!payload || typeof payload !== 'object') return null;
    var keys = Object.keys(payload);
    for (var i = 0; i < keys.length; i++) {
      if (Array.isArray(payload[keys[i]])) return payload[keys[i]].length;
    }
    return keys.length;
  }

  function bindSource(hero, canvas) {
    var chip = hero.querySelector('[data-holo-state]');
    var url = hero.getAttribute('data-holo-source');
    var noun = hero.getAttribute('data-holo-noun') || 'records';
    if (!url) return;                       // decoration, and the chip says so
    fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : Promise.reject(new Error('HTTP ' + r.status)); })
      .then(function (body) {
        var n = countOf(body);
        if (chip) {
          chip.className = 'vx-state is-live';
          chip.textContent = n === null ? 'live' : n + ' ' + noun;
        }
        if (n !== null) canvas.__holoIntensity = Math.max(0.2, Math.min(1, n / 12));
        else canvas.__holoIntensity = 0.6;
      })
      .catch(function () {
        if (chip) {
          chip.className = 'vx-state is-unavailable';
          chip.textContent = 'unreachable';
        }
      });
  }

  var heroes = [];

  function setup(hero, forcedName) {
    var canvas = hero.querySelector('canvas');
    if (!canvas) return;
    var name = forcedName || hero.getAttribute('data-scene') || 'rings';
    var draw = SCENES[name] || SCENES.rings;
    var item = { hero: hero, canvas: canvas, draw: draw, visible: false, intensity: 0.5 };
    heroes.push(item);
    bindSource(hero, canvas);

    if ('IntersectionObserver' in window) {
      new IntersectionObserver(function (entries) {
        item.visible = entries[0].isIntersecting;
      }, { threshold: 0.05 }).observe(hero);
    } else {
      item.visible = true;
    }
  }

  function paint(item, t) {
    var s = fit(item.canvas);
    var k = item.canvas.__holoIntensity || item.intensity;
    s.ctx.clearRect(0, 0, s.w, s.h);
    item.draw(s.ctx, s.w, s.h, t, k);
  }

  var start = 0;
  function loop(now) {
    if (!start) start = now;
    var t = now - start;
    heroes.forEach(function (h) {
      if (h.visible) paint(h, t);
    });
    requestAnimationFrame(loop);
  }

  function initScenes() {
    Array.prototype.forEach.call(document.querySelectorAll('[data-scene]'), function (el) {
      setup(el);
    });
    // The control-room hero ships a bare `data-holo-core` canvas with no scene
    // name; it is the orbital view, and it used to render as a black rectangle.
    Array.prototype.forEach.call(document.querySelectorAll('[data-holo-core]'), function (canvas) {
      var host = canvas.closest('.holo-hero__scene') || canvas.parentElement;
      if (host && !host.hasAttribute('data-scene')) setup(host, 'orbit');
    });
    if (!heroes.length) return;
    // First frame always paints, so a static page is never an empty rectangle.
    heroes.forEach(function (h) { paint(h, 0); });
    if (reduceMotion.matches) return;
    requestAnimationFrame(loop);
    window.addEventListener('resize', function () {
      heroes.forEach(function (h) { if (h.visible) paint(h, performance.now() - start); });
    }, { passive: true });
  }

  /* Pointer light: one listener for the whole document, and only the card
     under the pointer is touched. */
  function initSpotlight() {
    if (reduceMotion.matches || !window.matchMedia('(hover: hover)').matches) return;
    var cardSel = '.gx-card, .vx-card, .gx-panel, .holo-panel, .card, .chat-panel';
    var current = null, pending = false, lastX = 0, lastY = 0;
    document.addEventListener('pointermove', function (e) {
      var el = e.target.closest ? e.target.closest(cardSel) : null;
      if (!el) { current = null; return; }
      current = el; lastX = e.clientX; lastY = e.clientY;
      if (pending) return;
      pending = true;
      requestAnimationFrame(function () {
        pending = false;
        if (!current) return;
        var box = current.getBoundingClientRect();
        current.style.setProperty('--mx', ((lastX - box.left) / box.width * 100).toFixed(2) + '%');
        current.style.setProperty('--my', ((lastY - box.top) / box.height * 100).toFixed(2) + '%');
      });
    }, { passive: true });
  }

  /* A small tilt on the hero, and a magnet on the primary call to action. */
  function initTilt() {
    if (reduceMotion.matches) return;
    Array.prototype.forEach.call(document.querySelectorAll('[data-cx-tilt]'), function (el) {
      el.addEventListener('pointermove', function (e) {
        var box = el.getBoundingClientRect();
        var dx = (e.clientX - box.left) / box.width - 0.5;
        var dy = (e.clientY - box.top) / box.height - 0.5;
        el.style.transform = 'perspective(1200px) rotateX(' + (-dy * 2.2).toFixed(2) + 'deg) rotateY(' +
          (dx * 2.6).toFixed(2) + 'deg)';
      }, { passive: true });
      el.addEventListener('pointerleave', function () { el.style.transform = ''; });
    });
    Array.prototype.forEach.call(document.querySelectorAll('[data-cx-magnet]'), function (el) {
      el.addEventListener('pointermove', function (e) {
        var box = el.getBoundingClientRect();
        var dx = (e.clientX - (box.left + box.width / 2)) / box.width;
        var dy = (e.clientY - (box.top + box.height / 2)) / box.height;
        el.style.transform = 'translate(' + (dx * 6).toFixed(2) + 'px,' + (dy * 4).toFixed(2) + 'px)';
      }, { passive: true });
      el.addEventListener('pointerleave', function () { el.style.transform = ''; });
    });
  }

  /* The page-wide cursor light. One listener, one variable pair; the overlay
     itself is pure CSS and follows the pointer with a slow ease. */
  function initAura() {
    if (reduceMotion.matches || !window.matchMedia('(hover: hover)').matches) return;
    var pending = false, px = 50, py = 24;
    document.addEventListener('pointermove', function (e) {
      px = (e.clientX / window.innerWidth) * 100;
      py = (e.clientY / window.innerHeight) * 100;
      if (pending) return;
      pending = true;
      requestAnimationFrame(function () {
        pending = false;
        root.style.setProperty('--px', px.toFixed(2) + '%');
        root.style.setProperty('--py', py.toFixed(2) + '%');
      });
    }, { passive: true });
  }

  /* Reveal on scroll. The templates already emit data-gx-reveal and
     data-gx-delay, and nothing ever read them, so every panel arrived with a
     stagger that did not exist. The hiding rule is gated on the attribute this
     sets, so a page whose JS never runs shows all of its content. */
  function initReveal() {
    var els = document.querySelectorAll('[data-gx-reveal], [data-reveal]');
    if (!els.length) return;
    Array.prototype.forEach.call(els, function (el) {
      var delay = el.getAttribute('data-gx-delay');
      if (delay) el.style.setProperty('--reveal-delay', delay + 'ms');
      el.setAttribute('data-reveal', '');
    });
    root.setAttribute('data-reveal-ready', '');
    if (reduceMotion.matches || !('IntersectionObserver' in window)) {
      Array.prototype.forEach.call(els, function (el) { el.classList.add('is-in'); });
      return;
    }
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        entry.target.classList.add('is-in');
        io.unobserve(entry.target);
      });
    }, { rootMargin: '0px 0px -6% 0px', threshold: 0.05 });
    Array.prototype.forEach.call(els, function (el) {
      // Anything already on screen at load is revealed in the first callback.
      io.observe(el);
    });
  }

  function boot() {
    initScenes();
    initSpotlight();
    initTilt();
    initAura();
    initReveal();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
