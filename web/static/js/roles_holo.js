/* Holographic constellation for the roles page.
 *
 * GLUTEN sits at the core and the specialist roles orbit it. Every number on
 * screen comes from the API: a node exists because a role exists, its ring is
 * coloured by the status its duty just reported, and a packet only travels when
 * something actually happened (a duty pulsed, or a task was routed).
 *
 * No dependencies, ~30fps, DPR capped, paused when the tab is hidden. Under
 * prefers-reduced-motion a single still frame is drawn.
 */
(function () {
  'use strict';

  var XEN = '124,255,203';
  var CYAN = '34,211,238';
  var PURPLE = '168,85,247';
  var GOLD = '255,225,101';
  var RED = '248,113,113';
  var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  var STATUS = {
    ok: { rgb: XEN, label: 'ok' },
    degraded: { rgb: GOLD, label: 'degraded' },
    missing: { rgb: PURPLE, label: 'missing' },
    error: { rgb: RED, label: 'error' },
    unknown: { rgb: CYAN, label: 'idle' }
  };

  function rgba(c, a) { return 'rgba(' + c + ',' + a + ')'; }

  function mount(canvas, opts) {
    opts = opts || {};
    var ctx = canvas.getContext('2d');
    if (!ctx) return null;

    var nodes = [];
    var rootRegistered = false;
    var packets = [];
    var selected = null;
    var hovered = null;
    var ringPhase = 0;
    var sweep = 0;

    function size() {
      var dpr = Math.min(window.devicePixelRatio || 1, 2);
      var rect = canvas.getBoundingClientRect();
      canvas.width = Math.max(1, Math.floor(rect.width * dpr));
      canvas.height = Math.max(1, Math.floor(rect.height * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      return { w: rect.width, h: rect.height };
    }

    var box = size();
    window.addEventListener('resize', function () { box = size(); });

    function layout() {
      var cx = box.w / 2;
      var cy = box.h / 2;
      var radius = Math.max(90, Math.min(box.w, box.h) * 0.33);
      nodes.forEach(function (node, i) {
        var a = -Math.PI / 2 + (i / Math.max(nodes.length, 1)) * Math.PI * 2;
        node.angle = a;
        node.x = cx + Math.cos(a) * radius;
        node.y = cy + Math.sin(a) * radius * 0.92;
      });
      return { cx: cx, cy: cy, radius: radius };
    }

    /* ---------- primitives ---------- */

    function grid(w, h, t) {
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      ctx.strokeStyle = rgba(CYAN, 0.06);
      ctx.lineWidth = 1;
      var step = 46;
      for (var x = (t * 8) % step; x < w; x += step) {
        ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
      }
      for (var y = 0; y < h; y += step) {
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
      }
      ctx.restore();
    }

    function rings(geo, t) {
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      [1.06, 1.2, 1.42].forEach(function (k, i) {
        var r = geo.radius * k;
        ctx.strokeStyle = rgba(i === 1 ? PURPLE : CYAN, 0.12 - i * 0.02);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.ellipse(geo.cx, geo.cy, r, r * 0.92, 0, 0, Math.PI * 2);
        ctx.stroke();
        // orbit ticks rotate at different speeds, so the frame reads as alive
        var dir = i % 2 ? -1 : 1;
        for (var d = 0; d < 24; d++) {
          var a = (d / 24) * Math.PI * 2 + t * 0.16 * dir * (i + 1);
          var x1 = geo.cx + Math.cos(a) * r;
          var y1 = geo.cy + Math.sin(a) * r * 0.92;
          var x2 = geo.cx + Math.cos(a) * (r + 5);
          var y2 = geo.cy + Math.sin(a) * (r + 5) * 0.92;
          ctx.strokeStyle = rgba(CYAN, d % 3 === 0 ? 0.18 : 0.07);
          ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
        }
      });
      ctx.restore();
    }

    function core(geo, t) {
      var root = rootRegistered;
      var breathe = 0.5 + 0.5 * Math.sin(t * 1.6);
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      var glow = ctx.createRadialGradient(geo.cx, geo.cy, 0, geo.cx, geo.cy, 78);
      glow.addColorStop(0, rgba(XEN, 0.30 + 0.14 * breathe));
      glow.addColorStop(0.55, rgba(CYAN, 0.10));
      glow.addColorStop(1, rgba(CYAN, 0));
      ctx.fillStyle = glow;
      ctx.beginPath(); ctx.arc(geo.cx, geo.cy, 78, 0, Math.PI * 2); ctx.fill();

      ctx.strokeStyle = rgba(XEN, 0.75);
      ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.arc(geo.cx, geo.cy, 30, 0, Math.PI * 2); ctx.stroke();
      ctx.strokeStyle = rgba(CYAN, 0.30 + 0.2 * breathe);
      ctx.beginPath(); ctx.arc(geo.cx, geo.cy, 30 + 8 * breathe, 0, Math.PI * 2); ctx.stroke();
      ctx.restore();

      ctx.save();
      ctx.textAlign = 'center';
      ctx.fillStyle = rgba(XEN, 0.95);
      ctx.font = '600 13px ui-monospace, SFMono-Regular, Menlo, monospace';
      ctx.fillText('GLUTEN', geo.cx, geo.cy + 4);
      ctx.fillStyle = rgba(CYAN, 0.55);
      ctx.font = '10px ui-monospace, SFMono-Regular, Menlo, monospace';
      ctx.fillText(root ? 'root' : 'root not registered', geo.cx, geo.cy + 20);
      ctx.restore();
    }

    function edges(geo) {
      ctx.save();
      nodes.forEach(function (node) {
        var s = STATUS[node.status] || STATUS.unknown;
        var active = hovered === node || selected === node;
        ctx.strokeStyle = rgba(s.rgb, active ? 0.55 : 0.14);
        ctx.lineWidth = active ? 1.6 : 1;
        ctx.beginPath();
        ctx.moveTo(geo.cx, geo.cy);
        ctx.lineTo(node.x, node.y);
        ctx.stroke();
      });
      ctx.restore();
    }

    function packetsDraw(geo) {
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      packets.forEach(function (p) {
        var node = nodes[p.index];
        if (!node) return;
        var k = p.dir > 0 ? p.t : 1 - p.t;
        var x = geo.cx + (node.x - geo.cx) * k;
        var y = geo.cy + (node.y - geo.cy) * k;
        var glow = ctx.createRadialGradient(x, y, 0, x, y, 14);
        glow.addColorStop(0, rgba(p.rgb, 0.9));
        glow.addColorStop(1, rgba(p.rgb, 0));
        ctx.fillStyle = glow;
        ctx.beginPath(); ctx.arc(x, y, 14, 0, Math.PI * 2); ctx.fill();
      });
      ctx.restore();
    }

    function nodeDraw(node, t) {
      var s = STATUS[node.status] || STATUS.unknown;
      var flash = Math.max(0, 1 - (node.flash || 0) * 1.6);
      var r = 13 + (hovered === node ? 3 : 0) + (selected === node ? 2 : 0) + flash * 4;

      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      var glow = ctx.createRadialGradient(node.x, node.y, 0, node.x, node.y, r * 3.2);
      glow.addColorStop(0, rgba(s.rgb, 0.30 + flash * 0.5));
      glow.addColorStop(1, rgba(s.rgb, 0));
      ctx.fillStyle = glow;
      ctx.beginPath(); ctx.arc(node.x, node.y, r * 3.2, 0, Math.PI * 2); ctx.fill();
      ctx.restore();

      ctx.save();
      ctx.strokeStyle = rgba(s.rgb, 0.85);
      ctx.lineWidth = 1.4;
      // hexagon: a holoframe, not a generic dot
      ctx.beginPath();
      for (var i = 0; i < 6; i++) {
        var a = -Math.PI / 2 + i * Math.PI / 3 + t * 0.12;
        var px = node.x + Math.cos(a) * r;
        var py = node.y + Math.sin(a) * r;
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      }
      ctx.closePath();
      ctx.stroke();
      if (!node.registered) {
        ctx.setLineDash([3, 4]);
        ctx.strokeStyle = rgba(s.rgb, 0.4);
        ctx.beginPath(); ctx.arc(node.x, node.y, r + 6, 0, Math.PI * 2); ctx.stroke();
        ctx.setLineDash([]);
      }
      ctx.restore();

      ctx.save();
      ctx.textAlign = 'center';
      ctx.fillStyle = rgba('235,240,255', node.registered ? 0.92 : 0.55);
      ctx.font = '600 11px ui-monospace, SFMono-Regular, Menlo, monospace';
      ctx.fillText(node.display_name, node.x, node.y + r + 15);
      ctx.fillStyle = rgba(CYAN, 0.5);
      ctx.font = '9px ui-monospace, SFMono-Regular, Menlo, monospace';
      ctx.fillText(node.role_id, node.x, node.y + r + 26);
      if (node.status !== 'unknown') {
        ctx.fillStyle = rgba(s.rgb, 0.8);
        ctx.fillText(s.label, node.x, node.y + r + 37);
      }
      ctx.restore();
    }

    function sweepLine(w, h, t) {
      var y = ((t * 0.35) % 1) * h;
      var grad = ctx.createLinearGradient(0, y - 40, 0, y + 40);
      grad.addColorStop(0, rgba(CYAN, 0));
      grad.addColorStop(0.5, rgba(CYAN, 0.06));
      grad.addColorStop(1, rgba(CYAN, 0));
      ctx.fillStyle = grad;
      ctx.fillRect(0, y - 40, w, 80);
    }

    /* ---------- loop ---------- */

    function paint(t) {
      ctx.clearRect(0, 0, box.w, box.h);
      var geo = layout();
      grid(box.w, box.h, t);
      rings(geo, t);
      edges(geo);
      core(geo, t);
      nodes.forEach(function (node) { nodeDraw(node, t); });
      packetsDraw(geo);
      sweepLine(box.w, box.h, t);
    }

    var last = 0;
    function frame(now) {
      if (document.hidden) { requestAnimationFrame(frame); return; }
      if (now - last < 33) { requestAnimationFrame(frame); return; }
      var dt = Math.min(0.05, (now - last) / 1000) || 0.033;
      last = now;
      packets = packets.filter(function (p) {
        p.t += dt * 1.6;
        return p.t < 1;
      });
      nodes.forEach(function (node) {
        if (node.flash) node.flash = Math.max(0, node.flash - dt);
      });
      paint(now / 1000);
      requestAnimationFrame(frame);
    }

    /* ---------- public ---------- */

    function setRoles(payload) {
      var tree = (payload && payload.tree) || {};
      nodes = ((payload && payload.roles) || []).map(function (role) {
        return {
          role_id: role.role_id,
          display_name: role.display_name,
          title: role.title,
          purpose: role.purpose,
          tools: role.tools || [],
          never: role.never || [],
          registered: !!role.registered,
          available: !!role.available,
          status: 'unknown',
          duty: null,
          flash: 0
        };
      });
      rootRegistered = !!(tree.root && tree.root.registered);
      if (reduced) paint(0); else requestAnimationFrame(frame);
      return nodes.length;
    }

    function setPulse(results) {
      (results || []).forEach(function (result) {
        var node = nodes.filter(function (n) { return n.role_id === result.role_id; })[0];
        if (!node) return;
        node.status = result.status;
        node.duty = result;
        node.flash = 1;
        var s = STATUS[result.status] || STATUS.unknown;
        packets.push({ index: nodes.indexOf(node), t: 0, dir: 1, rgb: s.rgb });
      });
      if (reduced) paint(0);
    }

    function pulseRole(roleId) {
      var node = nodes.filter(function (n) { return n.role_id === roleId; })[0];
      if (!node) return;
      node.flash = 1;
      var s = STATUS[node.status] || STATUS.unknown;
      packets.push({ index: nodes.indexOf(node), t: 0, dir: 1, rgb: s.rgb });
      packets.push({ index: nodes.indexOf(node), t: 0, dir: -1, rgb: XEN });
    }

    function routeTo(roleId) {
      var node = nodes.filter(function (n) { return n.role_id === roleId; })[0];
      if (!node) return;
      node.flash = 1;
      packets.push({ index: nodes.indexOf(node), t: 0, dir: 1, rgb: GOLD });
      packets.push({ index: nodes.indexOf(node), t: 0, dir: 1, rgb: GOLD });
      selected = node;
      if (opts.onSelect) opts.onSelect(node);
    }

    function hit(x, y) {
      var found = null;
      nodes.forEach(function (node) {
        var dx = node.x - x, dy = node.y - y;
        if (dx * dx + dy * dy < 26 * 26) found = node;
      });
      return found;
    }

    canvas.addEventListener('pointermove', function (e) {
      var rect = canvas.getBoundingClientRect();
      var node = hit(e.clientX - rect.left, e.clientY - rect.top);
      hovered = node;
      canvas.style.cursor = node ? 'pointer' : 'default';
    });
    canvas.addEventListener('pointerleave', function () { hovered = null; });
    canvas.addEventListener('click', function (e) {
      var rect = canvas.getBoundingClientRect();
      var node = hit(e.clientX - rect.left, e.clientY - rect.top);
      if (!node) return;
      selected = node;
      node.flash = 1;
      if (opts.onSelect) opts.onSelect(node);
    });

    paint(0);
    if (!reduced) requestAnimationFrame(frame);

    return {
      setRoles: setRoles,
      setPulse: setPulse,
      pulseRole: pulseRole,
      routeTo: routeTo,
      nodes: function () { return nodes; }
    };
  }

  window.RolesHolo = { mount: mount };
})();
