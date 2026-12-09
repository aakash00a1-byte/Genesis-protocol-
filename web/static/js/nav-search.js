/* Filter the sidebar by name, path or both.
 *
 * The rail is short, but on a phone it scrolls and the labels are single words
 * ("Memory", "Tools"), which are easy to miss. Typing narrows the list instead
 * of hunting for it. "/" or Ctrl/Cmd+K focuses the box from anywhere, Enter
 * opens the first match, Escape clears.
 */
(function () {
  'use strict';

  var input = document.getElementById('navSearch');
  if (!input) return;

  var links = Array.prototype.slice.call(document.querySelectorAll('.gx-nav__link'));
  var sections = Array.prototype.slice.call(document.querySelectorAll('.gx-nav__section'));
  var empty = document.getElementById('navEmpty');
  var toggle = document.querySelector('[data-gx-rail-toggle]');

  function labelOf(link) {
    var spans = link.querySelectorAll('span');
    var text = spans.length ? spans[spans.length - 1].textContent : link.textContent;
    return (text || '').trim().toLowerCase();
  }

  function matches(link, query) {
    if (!query) return true;
    var href = (link.getAttribute('href') || '').toLowerCase();
    return labelOf(link).indexOf(query) !== -1 || href.indexOf(query) !== -1;
  }

  function apply() {
    var query = input.value.trim().toLowerCase();
    var shown = 0;
    links.forEach(function (link) {
      var hit = matches(link, query);
      link.hidden = !hit;
      if (hit) shown++;
    });
    sections.forEach(function (section) {
      section.hidden = !section.querySelector('.gx-nav__link:not([hidden])');
    });
    if (empty) empty.hidden = shown !== 0;
  }

  function openRailIfClosed() {
    if (input.offsetParent === null && toggle) toggle.click();
  }

  function focusBox() {
    openRailIfClosed();
    input.focus();
    input.select();
  }

  input.addEventListener('input', apply);

  input.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') {
      input.value = '';
      apply();
      input.blur();
      return;
    }
    if (event.key === 'Enter') {
      var first = links.filter(function (link) { return !link.hidden; })[0];
      if (first) {
        event.preventDefault();
        first.click();
      }
    }
  });

  document.addEventListener('keydown', function (event) {
    var active = document.activeElement;
    var tag = active ? active.tagName : '';
    var typing = /^(INPUT|TEXTAREA|SELECT)$/.test(tag) || (active && active.isContentEditable);
    if (typing) return;
    var slash = event.key === '/';
    var palette = (event.metaKey || event.ctrlKey) && String(event.key).toLowerCase() === 'k';
    if (slash || palette) {
      event.preventDefault();
      focusBox();
    }
  });
})();
