/* Holographic hero scenes.
 *
 * Each view declares one scene with data-scene. One rAF loop drives the
 * canvases that are on screen, at ~30fps, DPR capped, paused when the tab is
 * hidden. Under prefers-reduced-motion a single still frame is drawn and the
 * loop never starts, so the decoration can never become a stutter source.
 *
 * Scenes are drawn in a shallow 3D space (project + depth fog + additive
 * blending) rather than as flat shapes, and every scene reads the summary the
 * page's endpoint produced (el.__holo, set by holo-data.js): the number of
 * nodes, satellites, columns or blips is the number of records returned, never
 * a random count. A scene with no readable data keeps its schematic, veiled,
 * and the chip says why.
 */
(function () {
  'use strict';

  var XEN = '124,255,203';
  var CYAN = '34,211,238';
  var PURPLE = '168,85,247';
  var GOLD = '255,225,101';
  var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  var FOCAL = 640;
  var pointer = { x: 0, y: 0 };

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

  /* Scene size comes from the data, clamped to a sane range. A page with no
   * readable endpoint keeps the schematic fallback. */
  function records(el, fallback, max) {
    var n = el && el.__holo && el.__holo.state === 'live' ? el.__holo.count : 0;
    if (!n) return fallback;
    return Math.max(fallback, Math.min(n, max));
  }

  /* ---------- shallow 3D ---------- */

  function proj(cx, cy, x, y, z) {
    var k = FOCAL / (FOCAL + z);
    return { x: cx + x * k, y: cy + y * k, k: k };
  }

  function fog(k) { return Math.max(0, Math.min(1, (k - 0.45) / 0.75)); }
  function add(c) { c.globalCompositeOperation = 'lighter'; }
  function normal(c) { c.globalCompositeOperation = 'source-over'; }

  function dot(c, x, y, r, rgb, a) {
    c.beginPath();
    c.arc(x, y, r, 0, Math.PI * 2);
    c.fillStyle = rgba(rgb, a);
    c.fill();
  }

  function halo(c, x, y, r, rgb, a) {
    var g = c.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, rgba(rgb, a));
    g.addColorStop(0.4, rgba(rgb, a * 0.35));
    g.addColorStop(1, rgba(rgb, 0));
    c.beginPath(); c.arc(x, y, r, 0, Math.PI * 2);
    c.fillStyle = g; c.fill();
  }

  function seg(c, ax, ay, bx, by, rgb, a, width) {
    c.beginPath();
    c.moveTo(ax, ay); c.lineTo(bx, by);
    c.strokeStyle = rgba(rgb, a);
    c.lineWidth = width || 1;
    c.stroke();
  }

  function rotY(x, y, z, a) {
    var cs = Math.cos(a), sn = Math.sin(a);
    return { x: x * cs - z * sn, y: y, z: x * sn + z * cs };
  }

  function rotX(x, y, z, a) {
    var cs = Math.cos(a), sn = Math.sin(a);
    return { x: x, y: y * cs - z * sn, z: y * sn + z * cs };
  }

  /* Fibonacci sphere: even coverage without random clumping. */
  function spherePoints(n, radius) {
    var out = [], ga = Math.PI * (3 - Math.sqrt(5));
    for (var i = 0; i < n; i++) {
      var y = 1 - (i / Math.max(n - 1, 1)) * 2;
      var r = Math.sqrt(Math.max(0, 1 - y * y));
      var th = ga * i;
      out.push({ x: Math.cos(th) * r * radius, y: y * radius, z: Math.sin(th) * r * radius });
    }
    return out;
  }

  var scenes = {
    /* Models: nested orbits, satellites depth-sorted, each leaving a trail. */
    orbit: function (c, w, h, t, el) {
      var cx = w / 2, cy = h / 2;
      var n = records(el, 4, 14);
      var R = Math.min(w, h) * 0.42;
      add(c);
      halo(c, cx, cy, R * 0.5, PURPLE, 0.22);

      var rings = 3;
      for (var o = 0; o < rings; o++) {
        var rr = R * (0.34 + o * 0.22);
        c.beginPath();
        for (var s = 0; s <= 64; s++) {
          var a = (s / 64) * Math.PI * 2;
          var p = rotX(Math.cos(a) * rr, 0, Math.sin(a) * rr, 1.05 + o * 0.18);
          var q = proj(cx, cy, p.x, p.y, p.z);
          s ? c.lineTo(q.x, q.y) : c.moveTo(q.x, q.y);
        }
        c.strokeStyle = rgba(o === 1 ? CYAN : PURPLE, 0.20);
        c.lineWidth = 1;
        c.stroke();
      }

      var sats = [];
      for (var i = 0; i < n; i++) {
        var ring = i % rings;
        var rr2 = R * (0.34 + ring * 0.22);
        var ang = t * (0.35 + ring * 0.12) + (i / n) * Math.PI * 2;
        var p3 = rotX(Math.cos(ang) * rr2, 0, Math.sin(ang) * rr2, 1.05 + ring * 0.18);
        var q3 = proj(cx, cy, p3.x, p3.y, p3.z);
        sats.push({ x: q3.x, y: q3.y, k: q3.k, ang: ang, ring: ring });
      }
      sats.sort(function (m, n2) { return m.k - n2.k; });
      for (var j = 0; j < sats.length; j++) {
        var s1 = sats[j], f = fog(s1.k);
        var rr3 = R * (0.34 + s1.ring * 0.22);
        c.beginPath();
        for (var k = 1; k <= 8; k++) {
          var aa = s1.ang - k * 0.05;
          var tp = rotX(Math.cos(aa) * rr3, 0, Math.sin(aa) * rr3, 1.05 + s1.ring * 0.18);
          var tq = proj(cx, cy, tp.x, tp.y, tp.z);
          k === 1 ? c.moveTo(tq.x, tq.y) : c.lineTo(tq.x, tq.y);
        }
        c.strokeStyle = rgba(GOLD, 0.16 * f);
        c.lineWidth = 1.2;
        c.stroke();
        halo(c, s1.x, s1.y, 9 * s1.k, GOLD, 0.20 * f);
        dot(c, s1.x, s1.y, 2.4 * s1.k, GOLD, 0.9 * f);
      }

      halo(c, cx, cy, 22, CYAN, 0.55);
      dot(c, cx, cy, 4 + Math.sin(t * 2) * 1.2, CYAN, 0.95);
      normal(c);
    },

    /* Tools: a perspective workbench floor with a beam per resolved tool. */
    grid: function (c, w, h, t, el) {
      var horizon = h * 0.40, cx = w / 2;
      var n = records(el, 5, 16);
      add(c);

      var g = c.createLinearGradient(0, horizon - h * 0.30, 0, horizon + 8);
      g.addColorStop(0, rgba(PURPLE, 0));
      g.addColorStop(1, rgba(PURPLE, 0.28));
      c.fillStyle = g; c.fillRect(0, horizon - h * 0.30, w, h * 0.30 + 8);

      for (var i = -12; i <= 12; i++) {
        seg(c, cx + i * (w / 9), h, cx + i * (w / 120), horizon, PURPLE, 0.16);
      }
      for (var r = 0; r < 12; r++) {
        var k = ((r + (t * 0.5) % 1) / 12);
        var y = horizon + Math.pow(k, 2.2) * (h - horizon);
        seg(c, 0, y, w, y, CYAN, 0.06 + k * 0.16);
      }
      seg(c, 0, horizon, w, horizon, XEN, 0.30);

      var rand = rng(7);
      for (var b = 0; b < n; b++) {
        var bx = (rand() - 0.5) * w * 0.9;
        var bz = rand();
        var base = proj(cx, horizon + (h - horizon) * 0.35, bx, 0, bz * 260);
        var top = proj(cx, horizon + (h - horizon) * 0.35, bx, -(30 + rand() * 60) * (1 - bz * 0.6), bz * 260);
        var a2 = 0.10 + (1 - bz) * 0.32;
        seg(c, base.x, base.y, top.x, top.y, b === b % 3 ? CYAN : XEN, a2, 1.4);
        halo(c, top.x, top.y, 7, XEN, a2 * 0.9);
      }
      normal(c);
    },

    /* Skills: a rotating sphere of nodes joined to their neighbours. */
    constellation: function (c, w, h, t, el) {
      var cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.40;
      var n = records(el, 12, 34);
      var pts = spherePoints(n, R);
      var a1 = t * 0.22 + pointer.x * 0.5, a2 = 0.35 + pointer.y * 0.3;
      var view = [];
      for (var i = 0; i < pts.length; i++) {
        var p = rotY(pts[i].x, pts[i].y, pts[i].z, a1);
        p = rotX(p.x, p.y, p.z, a2);
        var q = proj(cx, cy, p.x, p.y, p.z);
        view.push({ x: q.x, y: q.y, k: q.k });
      }
      add(c);
      halo(c, cx, cy, R * 1.1, PURPLE, 0.16);
      for (var a = 0; a < view.length; a++) {
        var b = view[(a + 1) % view.length];
        var f = fog(Math.min(view[a].k, b.k));
        seg(c, view[a].x, view[a].y, b.x, b.y, CYAN, 0.10 + f * 0.22);
      }
      view.sort(function (m, n2) { return m.k - n2.k; });
      for (var j = 0; j < view.length; j++) {
        var f2 = fog(view[j].k);
        halo(c, view[j].x, view[j].y, 10 * view[j].k, XEN, 0.16 * f2);
        dot(c, view[j].x, view[j].y, 2.2 * view[j].k, XEN, 0.35 + f2 * 0.55);
      }
      normal(c);
    },

    /* Memory: a cubic mesh of nodes, denser as the store grows. */
    mesh: function (c, w, h, t, el) {
      var cx = w / 2, cy = h / 2, S = Math.min(w, h) * 0.30;
      var n = records(el, 3, 5);
      var a1 = t * 0.28 + pointer.x * 0.4, a2 = 0.5 + pointer.y * 0.25;
      var pts = [];
      for (var i = 0; i < n; i++) {
        for (var j = 0; j < n; j++) {
          for (var k = 0; k < n; k++) {
            var x = (i / (n - 1) - 0.5) * S * 2;
            var y = (j / (n - 1) - 0.5) * S * 2;
            var z = (k / (n - 1) - 0.5) * S * 2;
            var p = rotY(x, y, z, a1);
            p = rotX(p.x, p.y, p.z, a2);
            var q = proj(cx, cy, p.x, p.y, p.z);
            pts.push({ x: q.x, y: q.y, k: q.k, i: i, j: j, k: k });
          }
        }
      }
      function at(i2, j2, k2) {
        for (var m = 0; m < pts.length; m++) {
          var p2 = pts[m];
          if (p2.i === i2 && p2.j === j2 && p2.k === k2) return p2;
        }
        return null;
      }
      add(c);
      halo(c, cx, cy, S * 1.5, PURPLE, 0.14);
      for (var m2 = 0; m2 < pts.length; m2++) {
        var p0 = pts[m2], f = fog(p0.k);
        var nexts = [at(p0.i + 1, p0.j, p0.k), at(p0.i, p0.j + 1, p0.k), at(p0.i, p0.j, p0.k + 1)];
        for (var e = 0; e < nexts.length; e++) {
          if (!nexts[e]) continue;
          var f2 = fog(Math.min(p0.k, nexts[e].k));
          seg(c, p0.x, p0.y, nexts[e].x, nexts[e].y, CYAN, 0.05 + f2 * 0.20);
        }
        var pulse = 0.55 + 0.45 * Math.sin(t * 1.6 + p0.i + p0.j + p0.k);
        halo(c, p0.x, p0.y, 8 * p0.k, XEN, 0.10 * f * pulse);
        dot(c, p0.x, p0.y, 1.8 * p0.k, XEN, (0.20 + f * 0.5) * pulse);
      }
      normal(c);
    },

    /* History: a time axis, one glowing tick per stored conversation. */
    timeline: function (c, w, h, t, el) {
      var cy = h * 0.58, pad = w * 0.12;
      var n = records(el, 6, 24);
      add(c);
      var g = c.createLinearGradient(pad, 0, w - pad, 0);
      g.addColorStop(0, rgba(PURPLE, 0));
      g.addColorStop(0.5, rgba(CYAN, 0.55));
      g.addColorStop(1, rgba(PURPLE, 0));
      c.strokeStyle = g; c.lineWidth = 1.2;
      c.beginPath(); c.moveTo(pad, cy); c.lineTo(w - pad, cy); c.stroke();

      for (var i = 0; i < n; i++) {
        var x = pad + (i / Math.max(n - 1, 1)) * (w - pad * 2);
        var tall = i % 4 === 0 ? 22 : 12;
        seg(c, x, cy - tall, x, cy + tall, CYAN, 0.25);
        dot(c, x, cy, 2, XEN, 0.55);
      }
      var head = ((t * 0.16) % 1);
      var hx = pad + head * (w - pad * 2);
      halo(c, hx, cy, 26, XEN, 0.45);
      dot(c, hx, cy, 3.2, XEN, 0.95);
      for (var k = 1; k < 14; k++) {
        var tx = hx - k * 5;
        if (tx < pad) break;
        dot(c, tx, cy, 1.6, XEN, 0.35 * (1 - k / 14));
      }
      normal(c);
    },

    /* Knowledge: nodes on two orbits, chords carrying pulses between them. */
    graph: function (c, w, h, t, el) {
      var cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.36;
      var n = records(el, 8, 20);
      var outer = [], inner = [];
      for (var i = 0; i < n; i++) {
        var a = (i / n) * Math.PI * 2 + t * 0.10;
        outer.push({ x: cx + Math.cos(a) * R, y: cy + Math.sin(a) * R * 0.62 });
        var b = a + Math.PI / n + t * 0.16;
        inner.push({ x: cx + Math.cos(b) * R * 0.48, y: cy + Math.sin(b) * R * 0.30 });
      }
      add(c);
      halo(c, cx, cy, R * 0.9, PURPLE, 0.12);
      for (var j = 0; j < n; j++) {
        var o = outer[j], m = inner[(j * 3) % n];
        seg(c, o.x, o.y, m.x, m.y, CYAN, 0.12);
        var ph = (t * 0.5 + j / n) % 1;
        dot(c, o.x + (m.x - o.x) * ph, o.y + (m.y - o.y) * ph, 1.8, XEN, 0.75);
        dot(c, o.x, o.y, 2.4, XEN, 0.6);
        halo(c, o.x, o.y, 9, XEN, 0.14);
        dot(c, m.x, m.y, 1.8, GOLD, 0.55);
      }
      normal(c);
    },

    /* Runtime and guardian: a radar sweep over real blips. */
    rings: function (c, w, h, t, el) {
      var cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.42;
      var n = records(el, 3, 12);
      add(c);
      for (var r = 1; r <= 4; r++) {
        c.beginPath();
        c.arc(cx, cy, (R / 4) * r, 0, Math.PI * 2);
        c.strokeStyle = rgba(CYAN, 0.14);
        c.lineWidth = 1;
        c.stroke();
      }
      for (var s = 0; s < 12; s++) {
        var a = (s / 12) * Math.PI * 2;
        seg(c, cx + Math.cos(a) * R * 0.92, cy + Math.sin(a) * R * 0.92,
            cx + Math.cos(a) * R, cy + Math.sin(a) * R, XEN, 0.28);
      }
      var sweep = t * 0.9;
      for (var k = 0; k < 26; k++) {
        var aa = sweep - k * 0.035;
        seg(c, cx, cy, cx + Math.cos(aa) * R, cy + Math.sin(aa) * R, XEN, 0.16 * (1 - k / 26));
      }
      var rand = rng(11);
      for (var b = 0; b < n; b++) {
        var ang = rand() * Math.PI * 2, dist = R * (0.25 + rand() * 0.65);
        var bx = cx + Math.cos(ang) * dist, by = cy + Math.sin(ang) * dist;
        var age = ((sweep - ang + Math.PI * 4) % (Math.PI * 2)) / (Math.PI * 2);
        var a2 = Math.max(0, 1 - age * 1.4) * 0.8 + 0.12;
        halo(c, bx, by, 12, GOLD, a2 * 0.5);
        dot(c, bx, by, 2.6, GOLD, a2);
      }
      dot(c, cx, cy, 2.6, XEN, 0.9);
      normal(c);
    },

    /* Evolution: a wireframe surface, its height a function of time only. */
    wave: function (c, w, h, t, el) {
      var cols = records(el, 18, 30), rows = Math.max(6, Math.round(cols * 0.5));
      var cx = w / 2, cy = h * 0.58, span = Math.min(w * 0.86, 620), depth = 190;
      add(c);
      var grid = [];
      for (var i = 0; i <= cols; i++) {
        grid[i] = [];
        for (var j = 0; j <= rows; j++) {
          var u = i / cols - 0.5, v = j / rows - 0.5;
          var z = Math.sin(u * 6 + t * 1.1) * 14 + Math.cos(v * 5 - t * 0.8) * 12;
          var p = rotX(u * span, z, v * depth, 1.15);
          grid[i][j] = proj(cx, cy, p.x, p.y, p.z);
        }
      }
      for (var i2 = 0; i2 <= cols; i2++) {
        for (var j2 = 0; j2 <= rows; j2++) {
          var q = grid[i2][j2], f = fog(q.k);
          if (i2 < cols) seg(c, q.x, q.y, grid[i2 + 1][j2].x, grid[i2 + 1][j2].y, CYAN, 0.05 + f * 0.16);
          if (j2 < rows) seg(c, q.x, q.y, grid[i2][j2 + 1].x, grid[i2][j2 + 1].y, PURPLE, 0.05 + f * 0.14);
          if ((i2 + j2) % 5 === 0) dot(c, q.x, q.y, 1.4 * q.k, XEN, 0.25 + f * 0.35);
        }
      }
      normal(c);
    },

    /* Settings: a wireframe cube with a node on each corner. */
    cube: function (c, w, h, t, el) {
      var cx = w / 2, cy = h / 2, S = Math.min(w, h) * 0.26;
      var a1 = t * 0.42 + pointer.x * 0.4, a2 = 0.6 + Math.sin(t * 0.3) * 0.12 + pointer.y * 0.2;
      var verts = [];
      for (var i = 0; i < 8; i++) {
        var x = (i & 1 ? 1 : -1) * S, y = (i & 2 ? 1 : -1) * S, z = (i & 4 ? 1 : -1) * S;
        var p = rotY(x, y, z, a1);
        p = rotX(p.x, p.y, p.z, a2);
        verts.push(proj(cx, cy, p.x, p.y, p.z));
      }
      add(c);
      halo(c, cx, cy, S * 1.6, PURPLE, 0.16);
      for (var a = 0; a < 8; a++) {
        for (var b = a + 1; b < 8; b++) {
          var diff = a ^ b;
          if (diff !== 1 && diff !== 2 && diff !== 4) continue;
          var f = fog(Math.min(verts[a].k, verts[b].k));
          seg(c, verts[a].x, verts[a].y, verts[b].x, verts[b].y, CYAN, 0.10 + f * 0.28, 1.1);
        }
      }
      for (var v = 0; v < 8; v++) {
        var f2 = fog(verts[v].k);
        halo(c, verts[v].x, verts[v].y, 11 * verts[v].k, XEN, 0.16 * f2);
        dot(c, verts[v].x, verts[v].y, 2.4 * verts[v].k, XEN, 0.4 + f2 * 0.5);
      }
      normal(c);
    },

    /* Chat: a particle flow field, one stream per provider. */
    stream: function (c, w, h, t, el) {
      var n = records(el, 26, 60);
      var rand = rng(3);
      add(c);
      for (var i = 0; i < n; i++) {
        var base = rand();
        var lane = (base - 0.5) * h * 0.62;
        var speed = 0.25 + base * 0.5;
        var x = ((t * speed * 90 + base * w * 2) % (w + 120)) - 60;
        var y = h / 2 + lane + Math.sin(x * 0.012 + t * 1.4 + base * 6) * 10;
        var a = 0.25 + 0.5 * Math.abs(Math.sin(t + base * 9));
        halo(c, x, y, 10, i % 5 === 0 ? GOLD : XEN, a * 0.28);
        dot(c, x, y, 1.9, i % 5 === 0 ? GOLD : XEN, a);
        for (var k = 1; k <= 5; k++) {
          var tx = x - k * 6 * speed;
          var ty = h / 2 + lane + Math.sin(tx * 0.012 + t * 1.4 + base * 6) * 10;
          dot(c, tx, ty, 1.3, XEN, a * 0.16 * (1 - k / 5));
        }
      }
      normal(c);
    },
  };

  /* Instrument chrome drawn over every scene: corner brackets, a tick ring
   * and one slow scanline. Text lives in the telemetry box, never here. */
  function hud(c, w, h, t) {
    var pad = 14, arm = 22;
    c.strokeStyle = rgba(CYAN, 0.26);
    c.lineWidth = 1;
    [[pad, pad, 1, 1], [w - pad, pad, -1, 1], [pad, h - pad, 1, -1], [w - pad, h - pad, -1, -1]]
      .forEach(function (p) {
        c.beginPath();
        c.moveTo(p[0] + arm * p[2], p[1]);
        c.lineTo(p[0], p[1]);
        c.lineTo(p[0], p[1] + arm * p[3]);
        c.stroke();
      });

    var cx = w / 2, cy = h / 2, r = Math.min(w, h) * 0.47;
    for (var i = 0; i < 72; i++) {
      var a = (i / 72) * Math.PI * 2;
      var long = i % 6 === 0;
      seg(c, cx + Math.cos(a) * r, cy + Math.sin(a) * r,
          cx + Math.cos(a) * (r + (long ? 8 : 3)), cy + Math.sin(a) * (r + (long ? 8 : 3)),
          long ? XEN : CYAN, long ? 0.40 : 0.16);
    }

    c.save();
    c.translate(cx, cy);
    c.rotate(t * 0.22);
    c.setLineDash([5, 16]);
    c.beginPath();
    c.arc(0, 0, Math.min(w, h) * 0.41, 0, Math.PI * 2);
    c.strokeStyle = rgba(XEN, 0.30);
    c.lineWidth = 1;
    c.stroke();
    c.setLineDash([]);
    c.restore();

    var sy = ((t * 26) % (h + 60)) - 30;
    var g = c.createLinearGradient(0, sy, 0, sy + 30);
    g.addColorStop(0, rgba(XEN, 0));
    g.addColorStop(0.5, rgba(XEN, 0.10));
    g.addColorStop(1, rgba(XEN, 0));
    c.fillStyle = g;
    c.fillRect(0, sy, w, 30);
  }

  /* Data layer: one pulse per record the endpoint returned, capped so a large
   * store cannot turn the hero into a strobe. A scene with no readable data
   * keeps its schematic, veiled. */
  function activity(c, w, h, t, d) {
    if (!d) return;
    var cx = w / 2, cy = h / 2;
    if (d.state !== 'live') {
      c.fillStyle = 'rgba(5,6,10,0.62)';
      c.fillRect(0, 0, w, h);
      return;
    }
    var n = Math.min(d.count || 0, 40);
    add(c);
    for (var i = 0; i < n; i++) {
      var a = (i / Math.max(n, 1)) * Math.PI * 2 + t * 0.18;
      var r = h * (0.30 + 0.16 * ((i % 5) / 5));
      var x = cx + Math.cos(a) * r, y = cy + Math.sin(a) * r * 0.55;
      var pulse = 0.35 + 0.65 * Math.abs(Math.sin(t * 1.4 + i));
      dot(c, x, y, 1.6 + pulse * 1.4, XEN, 0.25 + pulse * 0.45);
    }
    normal(c);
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
      // The hero copy sits on the left, so on a wide viewport the figure moves
      // right instead of hiding under the text.
      var shift = box.w > 760 ? box.w * 0.17 : 0;
      ctx.save();
      ctx.translate(shift, 0);
      draw(ctx, box.w, box.h, time, el);
      activity(ctx, box.w, box.h, time, el.__holo);
      ctx.restore();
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
    window.addEventListener('pointermove', function (e) {
      pointer.x = (e.clientX / window.innerWidth - 0.5) * 2;
      pointer.y = (e.clientY / window.innerHeight - 0.5) * 2;
    }, { passive: true });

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
