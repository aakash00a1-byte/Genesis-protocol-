/* Holographic hero scenes.
 *
 * Each view declares one scene with data-scene. One rAF loop drives the
 * canvases that are on screen, at ~30fps, DPR capped, paused when the tab is
 * hidden. Under prefers-reduced-motion a single still frame is drawn and the
 * loop never starts, so the decoration can never become a stutter source.
 */
(function () {
  'use strict';

  var PURPLE = '168,85,247';
  var CYAN = '34,211,238';
  var GOLD = '255,225,101';
  var XEN = '124,255,203';
  var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function rgba(c, a) { return 'rgba(' + c + ',' + a + ')'; }

  // Deterministic layout: the same view looks the same on every load.
  function rng(seed) {
    return function () {
      seed |= 0; seed = (seed + 0x6D2B79F5) | 0;
      var t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }


  /* Instrument chrome drawn over every scene: brackets, ticks, a rotating
   * dashed ring and a scan line. It is what makes the hero read as a HUD
   * rather than a decorative gradient. */
  function hud(c, w, h, t) {
    var pad = 14, arm = 20;
    c.strokeStyle = rgba(CYAN, 0.30);
    c.lineWidth = 1;
    [[pad, pad, 1, 1], [w - pad, pad, -1, 1], [pad, h - pad, 1, -1], [w - pad, h - pad, -1, -1]]
      .forEach(function (p) {
        c.beginPath();
        c.moveTo(p[0] + arm * p[2], p[1]);
        c.lineTo(p[0], p[1]);
        c.lineTo(p[0], p[1] + arm * p[3]);
        c.stroke();
      });

    var cx = w / 2, cy = h / 2, r = Math.min(w, h) * 0.46;
    for (var i = 0; i < 60; i++) {
      var a = (i / 60) * Math.PI * 2;
      var long = i % 5 === 0;
      c.beginPath();
      c.moveTo(cx + Math.cos(a) * r, cy + Math.sin(a) * r);
      c.lineTo(cx + Math.cos(a) * (r + (long ? 7 : 3)), cy + Math.sin(a) * (r + (long ? 7 : 3)));
      c.strokeStyle = rgba(long ? XEN : CYAN, long ? 0.45 : 0.18);
      c.stroke();
    }

    c.save();
    c.translate(cx, cy);
    c.rotate(t * 0.25);
    c.setLineDash([6, 14]);
    c.beginPath();
    c.arc(0, 0, Math.min(w, h) * 0.40, 0, Math.PI * 2);
    c.strokeStyle = rgba(XEN, 0.35);
    c.lineWidth = 1;
    c.stroke();
    c.setLineDash([]);
    c.restore();

    var sy = ((t * 34) % (h + 40)) - 20;
    var g = c.createLinearGradient(0, sy, w, sy);
    g.addColorStop(0, rgba(CYAN, 0));
    g.addColorStop(0.5, rgba(XEN, 0.22));
    g.addColorStop(1, rgba(CYAN, 0));
    c.strokeStyle = g;
    c.beginPath(); c.moveTo(0, sy); c.lineTo(w, sy); c.stroke();
  }

  var scenes = {
    /* Models: a core with providers in orbit. */
    orbit: function (c, w, h, t) {
      var cx = w / 2, cy = h / 2;
      var glow = c.createRadialGradient(cx, cy, 0, cx, cy, h * 0.75);
      glow.addColorStop(0, rgba(PURPLE, 0.30));
      glow.addColorStop(1, rgba(PURPLE, 0));
      c.fillStyle = glow;
      c.fillRect(0, 0, w, h);
      for (var o = 0; o < 3; o++) {
        var rx = h * (0.32 + o * 0.22), ry = rx * 0.42;
        c.beginPath();
        c.ellipse(cx, cy, rx, ry, o * 0.5, 0, Math.PI * 2);
        c.strokeStyle = rgba(o === 1 ? CYAN : PURPLE, 0.22);
        c.lineWidth = 1;
        c.stroke();
        var a = t * (0.5 + o * 0.22) + o * 2.1;
        var px = cx + Math.cos(a) * rx, py = cy + Math.sin(a) * ry;
        c.beginPath(); c.arc(px, py, 3, 0, Math.PI * 2);
        c.fillStyle = rgba(GOLD, 0.9); c.fill();
      }
      c.beginPath(); c.arc(cx, cy, 5 + Math.sin(t * 2) * 1.5, 0, Math.PI * 2);
      c.fillStyle = rgba(CYAN, 0.9); c.fill();
    },

    /* Tools: a perspective grid, like a workbench floor. */
    grid: function (c, w, h, t) {
      var horizon = h * 0.42;
      c.strokeStyle = rgba(PURPLE, 0.20);
      c.lineWidth = 1;
      for (var i = -10; i <= 10; i++) {
        c.beginPath();
        c.moveTo(w / 2 + i * (w / 14), h);
        c.lineTo(w / 2 + i * (w / 90), horizon);
        c.stroke();
      }
      for (var r = 0; r < 9; r++) {
        var k = (r + (t * 0.6 % 1)) / 9;
        var y = horizon + Math.pow(k, 2.1) * (h - horizon);
        c.strokeStyle = rgba(CYAN, 0.10 + k * 0.16);
        c.beginPath(); c.moveTo(0, y); c.lineTo(w, y); c.stroke();
      }
      var g = c.createLinearGradient(0, horizon - 30, 0, horizon + 30);
      g.addColorStop(0, rgba(CYAN, 0));
      g.addColorStop(0.5, rgba(CYAN, 0.22));
      g.addColorStop(1, rgba(CYAN, 0));
      c.fillStyle = g; c.fillRect(0, horizon - 30, w, 60);
    },

    /* Skills: a constellation of capability points. */
    constellation: function (c, w, h, t) {
      var rand = rng(7), pts = [];
      for (var i = 0; i < 26; i++) {
        pts.push({
          x: rand() * w,
          y: rand() * h,
          r: 1 + rand() * 2,
          ph: rand() * Math.PI * 2,
        });
      }
      for (var a = 0; a < pts.length; a++) {
        for (var b = a + 1; b < pts.length; b++) {
          var dx = pts[a].x - pts[b].x, dy = pts[a].y - pts[b].y;
          var d = Math.sqrt(dx * dx + dy * dy);
          if (d < h * 0.42) {
            c.strokeStyle = rgba(PURPLE, 0.16 * (1 - d / (h * 0.42)));
            c.beginPath(); c.moveTo(pts[a].x, pts[a].y); c.lineTo(pts[b].x, pts[b].y); c.stroke();
          }
        }
      }
      pts.forEach(function (p) {
        var pulse = 0.45 + 0.55 * Math.abs(Math.sin(t * 1.2 + p.ph));
        c.beginPath(); c.arc(p.x, p.y, p.r, 0, Math.PI * 2);
        c.fillStyle = rgba(GOLD, pulse * 0.85); c.fill();
      });
    },

    /* Memory: a lattice that breathes. */
    lattice: function (c, w, h, t) {
      var cols = 16, rows = 6;
      for (var x = 0; x < cols; x++) {
        for (var y = 0; y < rows; y++) {
          var px = (x + 0.5) * (w / cols);
          var py = (y + 0.5) * (h / rows);
          var wave = Math.sin(t * 1.6 + x * 0.55 + y * 0.9);
          var a = 0.10 + 0.55 * Math.max(0, wave);
          c.beginPath();
          c.arc(px, py, 1.2 + Math.max(0, wave) * 1.8, 0, Math.PI * 2);
          c.fillStyle = rgba(wave > 0.2 ? CYAN : PURPLE, a);
          c.fill();
        }
      }
    },

    /* History: light trails moving through time. */
    timeline: function (c, w, h, t) {
      for (var i = 0; i < 7; i++) {
        var y = h * (0.16 + i * 0.115);
        var speed = 40 + i * 26;
        var x = (t * speed + i * 190) % (w + 240) - 120;
        var g = c.createLinearGradient(x - 120, y, x + 30, y);
        g.addColorStop(0, rgba(PURPLE, 0));
        g.addColorStop(0.8, rgba(i % 2 ? CYAN : PURPLE, 0.45));
        g.addColorStop(1, rgba(GOLD, 0.85));
        c.strokeStyle = g;
        c.lineWidth = 1.6;
        c.beginPath(); c.moveTo(x - 120, y); c.lineTo(x + 30, y); c.stroke();
      }
    },

    /* Knowledge: a drifting graph of nodes and edges. */
    graph: function (c, w, h, t) {
      var rand = rng(21), n = [];
      for (var i = 0; i < 18; i++) {
        n.push({
          x: rand() * w, y: rand() * h,
          vx: (rand() - 0.5) * 14, vy: (rand() - 0.5) * 10,
          r: 1.6 + rand() * 2.2,
        });
      }
      n.forEach(function (p) {
        p.x += p.vx * 0.016; p.y += p.vy * 0.016;
        if (p.x < 0 || p.x > w) p.vx *= -1;
        if (p.y < 0 || p.y > h) p.vy *= -1;
      });
      for (var a = 0; a < n.length; a++) {
        for (var b = a + 1; b < n.length; b++) {
          var d = Math.hypot(n[a].x - n[b].x, n[a].y - n[b].y);
          if (d < h * 0.5) {
            c.strokeStyle = rgba(CYAN, 0.18 * (1 - d / (h * 0.5)));
            c.beginPath(); c.moveTo(n[a].x, n[a].y); c.lineTo(n[b].x, n[b].y); c.stroke();
          }
        }
      }
      n.forEach(function (p, i) {
        c.beginPath(); c.arc(p.x, p.y, p.r, 0, Math.PI * 2);
        c.fillStyle = rgba(i % 4 === 0 ? GOLD : PURPLE, 0.8); c.fill();
      });
      void t;
    },

    /* Capabilities: concentric instrument rings. */
    rings: function (c, w, h, t) {
      var cx = w / 2, cy = h / 2;
      for (var i = 0; i < 4; i++) {
        var r = h * (0.16 + i * 0.13);
        c.beginPath(); c.arc(cx, cy, r, 0, Math.PI * 2);
        c.strokeStyle = rgba(PURPLE, 0.16); c.lineWidth = 1; c.stroke();
        var start = t * (0.4 + i * 0.3) + i;
        c.beginPath();
        c.arc(cx, cy, r, start, start + 0.9 + i * 0.15);
        c.strokeStyle = rgba(i % 2 ? CYAN : GOLD, 0.7);
        c.lineWidth = 2;
        c.stroke();
      }
      c.beginPath(); c.arc(cx, cy, 3, 0, Math.PI * 2);
      c.fillStyle = rgba(GOLD, 0.95); c.fill();
    },

    /* Voice: a standing wave. */
    wave: function (c, w, h, t) {
      for (var layer = 0; layer < 3; layer++) {
        c.beginPath();
        for (var x = 0; x <= w; x += 6) {
          var k = x / w;
          var amp = h * (0.16 - layer * 0.035);
          var y = h / 2 + Math.sin(k * Math.PI * 6 + t * (2.2 + layer)) * amp * Math.sin(k * Math.PI);
          if (x === 0) c.moveTo(x, y); else c.lineTo(x, y);
        }
        c.strokeStyle = rgba(layer === 1 ? CYAN : PURPLE, 0.45 - layer * 0.1);
        c.lineWidth = 1.6;
        c.stroke();
      }
    },

    /* Files: a rotating wireframe cube. */
    cube: function (c, w, h, t) {
      var cx = w / 2, cy = h / 2, s = Math.min(w, h) * 0.22;
      var ax = t * 0.7, ay = t * 0.45;
      var v = [[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
               [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]];
      var p = v.map(function (q) {
        var x1 = q[0] * Math.cos(ay) - q[2] * Math.sin(ay);
        var z1 = q[0] * Math.sin(ay) + q[2] * Math.cos(ay);
        var y1 = q[1] * Math.cos(ax) - z1 * Math.sin(ax);
        var z2 = q[1] * Math.sin(ax) + z1 * Math.cos(ax);
        var f = 1 / (2.6 - z2 * 0.35);
        return [cx + x1 * s * f * 2.2, cy + y1 * s * f * 2.2];
      });
      var edges = [[0,1],[1,2],[2,3],[3,0],[4,5],[5,6],[6,7],[7,4],[0,4],[1,5],[2,6],[3,7]];
      edges.forEach(function (e) {
        c.beginPath();
        c.moveTo(p[e[0]][0], p[e[0]][1]);
        c.lineTo(p[e[1]][0], p[e[1]][1]);
        c.strokeStyle = rgba(CYAN, 0.35);
        c.lineWidth = 1;
        c.stroke();
      });
      p.forEach(function (q) {
        c.beginPath(); c.arc(q[0], q[1], 1.8, 0, Math.PI * 2);
        c.fillStyle = rgba(PURPLE, 0.9); c.fill();
      });
    },

    /* Prompts: columns of falling signal. */
    stream: function (c, w, h, t) {
      var rand = rng(99);
      for (var col = 0; col < 26; col++) {
        var x = rand() * w;
        var len = 18 + rand() * 44;
        var speed = 26 + rand() * 46;
        var y = (t * speed + rand() * h) % (h + len) - len;
        var g = c.createLinearGradient(x, y, x, y + len);
        g.addColorStop(0, rgba(CYAN, 0));
        g.addColorStop(0.85, rgba(PURPLE, 0.35));
        g.addColorStop(1, rgba(CYAN, 0.55));
        c.strokeStyle = g;
        c.lineWidth = 1.2;
        c.beginPath(); c.moveTo(x, y); c.lineTo(x, y + len); c.stroke();
      }
    },
  };

  /* Data layer: one pulse per record the endpoint actually returned, capped so
   * a large store cannot turn the hero into a strobe. A scene with no data
   * keeps its schematic, veiled, and the chip says why. */
  function activity(c, w, h, t, d) {
    if (!d) return;
    var cx = w / 2, cy = h / 2;
    if (d.state !== 'live') {
      c.fillStyle = 'rgba(5,6,10,0.62)';
      c.fillRect(0, 0, w, h);
      return;
    }
    var n = Math.min(d.count || 0, 40);
    for (var i = 0; i < n; i++) {
      var a = (i / Math.max(n, 1)) * Math.PI * 2 + t * 0.18;
      var r = h * (0.30 + 0.16 * ((i % 5) / 5));
      var x = cx + Math.cos(a) * r, y = cy + Math.sin(a) * r * 0.55;
      var pulse = 0.35 + 0.65 * Math.abs(Math.sin(t * 1.4 + i));
      c.beginPath(); c.arc(x, y, 1.6 + pulse * 1.4, 0, Math.PI * 2);
      c.fillStyle = rgba(XEN, 0.25 + pulse * 0.45);
      c.fill();
    }
  }

  function mount(el) {
    var canvas = el.querySelector('canvas');
    if (!canvas) return null;
    var name = el.dataset.scene;
    var draw = scenes[name];
    if (!draw) return null;
    var ctx = canvas.getContext('2d');
    if (!ctx) return null;

    function size() {
      var dpr = Math.min(window.devicePixelRatio || 1, 2);
      var rect = el.getBoundingClientRect();
      canvas.width = Math.max(1, Math.floor(rect.width * dpr));
      canvas.height = Math.max(1, Math.floor(rect.height * dpr));
      canvas.style.width = rect.width + 'px';
      canvas.style.height = rect.height + 'px';
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      return { w: rect.width, h: rect.height };
    }

    var box = size();
    window.addEventListener('resize', function () { box = size(); });

    function paint(time) {
      ctx.clearRect(0, 0, box.w, box.h);
      draw(ctx, box.w, box.h, time);
      activity(ctx, box.w, box.h, time, el.__holo);
      hud(ctx, box.w, box.h, time);
    }

    if (reduced) { paint(0); return null; }

    var last = 0;
    function frame(now) {
      if (document.hidden) { requestAnimationFrame(frame); return; }
      if (now - last < 33) { requestAnimationFrame(frame); return; }
      last = now;
      paint(now / 1000);
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
    return draw;
  }

  function boot() {
    var mounted = 0;
    Array.prototype.forEach.call(document.querySelectorAll('[data-scene]'), function (el) {
      if (mount(el)) mounted++;
    });
    document.documentElement.dataset.holoScenes = String(mounted);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
