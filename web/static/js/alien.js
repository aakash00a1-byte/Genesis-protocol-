/* Alien-tech chrome: drifting sky, boot sequence, reticle, hero telemetry and
 * the title decode. Decoration only — with prefers-reduced-motion the boot and
 * reticle never appear, the sky is one still frame and the titles are plain.
 */
(function () {
  'use strict';

  var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var finePointer = window.matchMedia && window.matchMedia('(pointer: fine)').matches;
  var GLYPHS = 'ΔΞΨΩλπΣΦ⊕⊗⟡⟢◈◉⌬⍟⎔⏃⏚';

  /* ---------- sky ---------- */
  function sky() {
    var canvas = document.getElementById('alienSky');
    if (!canvas || !canvas.getContext) return;
    var ctx = canvas.getContext('2d');
    if (!ctx) return;
    var stars = [], blobs = [];
    var rand = (function (seed) {
      return function () {
        seed |= 0; seed = (seed + 0x6D2B79F5) | 0;
        var t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
      };
    })(1337);

    function size() {
      var dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.floor(window.innerWidth * dpr);
      canvas.height = Math.floor(window.innerHeight * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      stars = [];
      var count = window.innerWidth < 760 ? 42 : 110;
      for (var i = 0; i < count; i++) {
        stars.push({
          x: rand() * window.innerWidth,
          y: rand() * window.innerHeight,
          r: 0.4 + rand() * 1.3,
          a: 0.15 + rand() * 0.6,
          sp: 0.15 + rand() * 0.5,
          ph: rand() * Math.PI * 2,
        });
      }
      blobs = [
        { x: 0.18, y: 0.12, r: 0.55, c: '178,107,255' },
        { x: 0.82, y: 0.28, r: 0.48, c: '70,224,255' },
        { x: 0.55, y: 0.86, r: 0.6, c: '124,255,203' },
      ];
    }
    size();
    window.addEventListener('resize', size);

    function paint(t) {
      var w = window.innerWidth, h = window.innerHeight;
      ctx.clearRect(0, 0, w, h);
      blobs.forEach(function (b, i) {
        var drift = Math.sin(t * 0.12 + i) * 40;
        var g = ctx.createRadialGradient(
          b.x * w + drift, b.y * h, 0,
          b.x * w + drift, b.y * h, b.r * Math.max(w, h) * 0.55
        );
        g.addColorStop(0, 'rgba(' + b.c + ',0.10)');
        g.addColorStop(1, 'rgba(' + b.c + ',0)');
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, w, h);
      });
      stars.forEach(function (s) {
        var twinkle = reduced ? s.a : s.a * (0.45 + 0.55 * Math.abs(Math.sin(t * s.sp + s.ph)));
        ctx.beginPath();
        ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(214,255,247,' + twinkle.toFixed(3) + ')';
        ctx.fill();
      });
    }

    if (reduced) { paint(0); return; }
    var last = 0;
    function loop(now) {
      if (!document.hidden && now - last > 33) { last = now; paint(now / 1000); }
      requestAnimationFrame(loop);
    }
    requestAnimationFrame(loop);
  }

  /* ---------- boot ---------- */
  function boot() {
    if (reduced) return;
    try {
      if (window.sessionStorage.getItem('gluten_booted') === '1') return;
      window.sessionStorage.setItem('gluten_booted', '1');
    } catch (e) { /* storage blocked: show it once per page load */ }
    var box = document.createElement('div');
    box.id = 'alienBoot';
    box.innerHTML =
      '<div><div class="boot-ring"></div>' +
      '<div class="boot-line">initializing substrate</div>' +
      '<div class="boot-bar"><i></i></div></div>';
    document.body.appendChild(box);
    setTimeout(function () { box.classList.add('is-done'); }, 900);
    setTimeout(function () { box.remove(); }, 1400);
  }

  /* ---------- reticle ---------- */
  function reticle() {
    if (reduced || !finePointer) return;
    var dot = document.createElement('div');
    dot.id = 'alienReticle';
    document.body.appendChild(dot);
    var tx = -100, ty = -100, x = -100, y = -100;
    window.addEventListener('pointermove', function (e) {
      tx = e.clientX; ty = e.clientY;
      dot.classList.add('is-on');
    }, { passive: true });
    window.addEventListener('pointerdown', function () {
      dot.style.transform = 'scale(0.72)';
      setTimeout(function () { dot.style.transform = ''; }, 140);
    }, { passive: true });
    (function follow() {
      x += (tx - x) * 0.22;
      y += (ty - y) * 0.22;
      dot.style.left = x + 'px';
      dot.style.top = y + 'px';
      requestAnimationFrame(follow);
    })();
  }

  /* ---------- hero telemetry ----------
   * Everything printed here is read back from the bound endpoint summary
   * (hero.__holo, set by holo-data.js). Nothing here may claim a connection
   * the page has not made: a hero with no source says "no source". */
  var STATE_COLOR = {
    live: '#35e0c8',
    verified: '#4ade80',
    'owner only': '#ffc53d',
    unavailable: '#6f7b8d',
    error: '#ff4d4d'
  };

  function telemetry() {
    var started = Date.now();
    Array.prototype.forEach.call(document.querySelectorAll('.vx-hero'), function (hero) {
      var box = document.createElement('div');
      box.className = 'vx-telemetry';
      var scene = hero.dataset.scene || 'none';
      box.innerHTML =
        '<span><i class="vx-live-dot"></i><b class="js-state">connecting</b></span>' +
        '<span class="js-count">\u2014</span>' +
        '<span class="js-uptime">t+ 00:00</span>' +
        '<span>scene ' + scene + '</span>';
      hero.appendChild(box);

      var stateEl = box.querySelector('.js-state');
      var countEl = box.querySelector('.js-count');
      var dot = box.querySelector('.vx-live-dot');
      var up = box.querySelector('.js-uptime');

      function sync() {
        var d = hero.__holo;
        if (!d) {
          stateEl.textContent = 'no source';
          countEl.textContent = '\u2014';
          dot.style.background = STATE_COLOR.unavailable;
          dot.style.animation = 'none';
          return;
        }
        stateEl.textContent = d.state;
        var noun = d.noun || 'records';
        countEl.textContent = d.state === 'live'
          ? d.count + ' ' + noun
          : 'not readable';
        dot.style.background = STATE_COLOR[d.state] || STATE_COLOR.unavailable;
        if (d.state !== 'live') dot.style.animation = 'none';
      }

      sync();
      setInterval(function () {
        sync();
        var s = Math.floor((Date.now() - started) / 1000);
        var mm = String(Math.floor(s / 60)).padStart(2, '0');
        var ss = String(s % 60).padStart(2, '0');
        up.textContent = 't+ ' + mm + ':' + ss;
      }, 1000);
    });
  }

  /* ---------- title decode ---------- */
  function decode() {
    if (reduced) return;
    Array.prototype.forEach.call(document.querySelectorAll('.vx-hero__text h1'), function (h) {
      var final = h.textContent;
      if (!final) return;
      var frame = 0;
      var steps = 16;
      var timer = setInterval(function () {
        frame++;
        var out = '';
        for (var i = 0; i < final.length; i++) {
          var settled = (frame / steps) * final.length > i;
          out += settled || final[i] === ' ' ? final[i] : GLYPHS[Math.floor(Math.random() * GLYPHS.length)];
        }
        h.textContent = out;
        if (frame >= steps) { clearInterval(timer); h.textContent = final; }
      }, 32);
    });
  }

  function start() {
    sky();
    boot();
    reticle();
    telemetry();
    decode();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }
})();
