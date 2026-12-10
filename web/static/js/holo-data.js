/* Binds a hero scene to a real endpoint.
 *
 * A hero declares data-holo-source="<endpoint>". This module fetches it once,
 * reduces the response to a small summary, writes the honest state chip, and
 * hands the summary to holo.js through el.__holo. If the endpoint is missing,
 * blocked or broken, the scene is dimmed and the chip says so - the canvas
 * never claims activity it cannot back with data.
 */
(function () {
  'use strict';

  var STATES = ['live', 'verified', 'owner only', 'unavailable', 'error'];

  function resolve(d, path) {
    if (!path) return undefined;
    return path.split('.').reduce(function (acc, k) {
      return acc == null ? undefined : acc[k];
    }, d);
  }

  function measure(v) {
    if (v == null) return null;
    if (Array.isArray(v)) return v.length;
    if (typeof v === 'object') return Object.keys(v).length;
    if (typeof v === 'number') return v;
    return null;
  }

  function countOf(d) {
    if (Array.isArray(d)) return d.length;
    if (!d || typeof d !== 'object') return null;
    var keys = ['items', 'rows', 'results', 'memories', 'conversations', 'tasks',
                'skills', 'agents', 'entries', 'events', 'tools', 'providers', 'models'];
    for (var i = 0; i < keys.length; i++) {
      var v = d[keys[i]];
      if (Array.isArray(v)) return v.length;
      if (v && typeof v === 'object') {
        // providers/agents are often {name: bool} or {name: {...}}
        return Object.keys(v).filter(function (k) {
          var x = v[k];
          return x === true || (x && typeof x === 'object' && x.configured !== false);
        }).length;
      }
    }
    return Object.keys(d).length;
  }

  function setChip(el, state, text) {
    var chip = el.querySelector('[data-holo-state]');
    if (!chip) return;
    chip.className = 'vx-state is-' + state.replace(/\s+/g, '-');
    chip.textContent = text || state;
  }

  function bind(el) {
    var src = el.getAttribute('data-holo-source');
    if (!src) { setChip(el, 'unavailable', 'schematic · no data source'); return; }
    setChip(el, 'unavailable', 'connecting…');

    fetch(src, { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
      .then(function (r) {
        if (r.status === 403) {
          el.__holo = { state: 'owner only', count: 0 };
          setChip(el, 'owner only', 'owner only · ' + src);
          return null;
        }
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function (d) {
        if (d === null) return;
        var path = el.getAttribute('data-holo-count');
        var noun = el.getAttribute('data-holo-noun') || 'records';
        var n = path ? measure(resolve(d, path)) : null;
        if (n == null) n = countOf(d);
        el.__holo = { state: 'live', count: n == null ? 0 : n, noun: noun, raw: d };
        setChip(el, 'live', (n == null ? 'live' : n + ' ' + noun) + ' · ' + src);
      })
      .catch(function () {
        el.__holo = { state: 'error', count: 0 };
        setChip(el, 'error', 'unavailable · ' + src);
      });
  }

  function boot() {
    Array.prototype.forEach.call(document.querySelectorAll('[data-holo-source]'), bind);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
