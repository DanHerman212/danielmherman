/* Synthetic Patient Directory (/demo/patients/) live search, filter, and clickable rows. */
(function () {
  'use strict';

  var searchInput = document.getElementById('dir-search');
  var countEl = document.getElementById('dir-count');
  var emptyEl = document.getElementById('dir-empty');
  var rows = Array.prototype.slice.call(document.querySelectorAll('.dir-row'));
  var filterButtons = Array.prototype.slice.call(document.querySelectorAll('.dir-filter-btn'));
  if (!rows.length) return;

  var activeFilter = 'all';

  function matchesFilter(haystack, filterKey) {
    if (filterKey === 'all') return true;
    if (filterKey === 'emergency') return haystack.indexOf('emergency admission') !== -1;
    if (filterKey === 'elective') return haystack.indexOf('elective admission') !== -1;
    if (filterKey === 'prior') return haystack.indexOf('prior admission') !== -1;
    if (filterKey === 'rehab') {
      return haystack.indexOf('rehab') !== -1 || haystack.indexOf('skilled nursing') !== -1;
    }
    return true;
  }

  function applyFilters() {
    var query = searchInput ? searchInput.value.trim().toLowerCase() : '';
    var shown = 0;

    rows.forEach(function (row) {
      var haystack = (row.getAttribute('data-search') || '').toLowerCase();
      var matchesQuery = !query || haystack.indexOf(query) !== -1;
      var visible = matchesQuery && matchesFilter(haystack, activeFilter);
      row.hidden = !visible;
      if (visible) shown += 1;
    });

    if (countEl) {
      countEl.textContent = shown + ' of ' + rows.length + ' synthetic patients';
    }
    if (emptyEl) {
      emptyEl.hidden = shown > 0;
    }
  }

  rows.forEach(function (row) {
    row.addEventListener('click', function (event) {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      var anchor = event.target.closest ? event.target.closest('a') : null;
      if (anchor) return;
      var href = row.getAttribute('data-href');
      if (href) window.location.href = href;
    });

    row.addEventListener('keydown', function (event) {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      var href = row.getAttribute('data-href');
      if (href) window.location.href = href;
    });
  });

  if (searchInput) {
    searchInput.addEventListener('input', applyFilters);
  }

  filterButtons.forEach(function (btn) {
    btn.addEventListener('click', function () {
      activeFilter = btn.getAttribute('data-filter') || 'all';
      filterButtons.forEach(function (other) {
        other.setAttribute('aria-pressed', other === btn ? 'true' : 'false');
      });
      applyFilters();
    });
  });

  applyFilters();
})();
