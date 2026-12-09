/* Shared helpers for the per-option views. No framework, no build step. */
(function () {
  'use strict';

  async function vxFetch(url, options) {
    const res = await fetch(url, Object.assign({ headers: { 'Accept': 'application/json' } }, options || {}));
    if (res.status === 401) {
      // A view that silently renders nothing on an expired session looks broken.
      location.href = '/login';
      throw new Error('unauthenticated');
    }
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || ('HTTP ' + res.status));
    return body;
  }

  function vxEl(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }

  function vxSkeletons(mount, count, cls) {
    mount.innerHTML = '';
    for (let i = 0; i < count; i++) mount.appendChild(vxEl('div', 'vx-skeleton ' + (cls || '')));
  }

  function vxToast(message, kind) {
    const el = vxEl('div', 'vx-toast', message);
    if (kind === 'error') el.style.borderColor = 'rgba(248,113,113,0.5)';
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 3600);
  }

  function vxEmpty(mount, title, hint) {
    mount.innerHTML = '';
    const box = vxEl('div', 'vx-empty');
    box.appendChild(vxEl('strong', '', title));
    if (hint) box.appendChild(vxEl('span', '', hint));
    mount.appendChild(box);
  }

  function vxCountUp(el, target) {
    const start = performance.now();
    const from = 0;
    function step(now) {
      const t = Math.min(1, (now - start) / 600);
      el.textContent = String(Math.round(from + (target - from) * (1 - Math.pow(1 - t, 3))));
      if (t < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }

  window.vx = { fetch: vxFetch, el: vxEl, skeletons: vxSkeletons, toast: vxToast, empty: vxEmpty, countUp: vxCountUp };
})();
