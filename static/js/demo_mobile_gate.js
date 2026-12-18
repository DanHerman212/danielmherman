/* Mobile "Please use desktop" interstitial controller for /accounts/login/ and /demo/a2ui/. */
(function () {
  'use strict';

  var STORAGE_KEY = 'ecc_mobile_gate_dismissed';
  var gate = document.getElementById('cp-mobile-gate');
  if (!gate) return;

  function isDismissed() {
    try {
      return sessionStorage.getItem(STORAGE_KEY) === '1';
    } catch (_err) {
      return false;
    }
  }

  function dismissGate() {
    try {
      sessionStorage.setItem(STORAGE_KEY, '1');
    } catch (_err) {
      // Ignore storage restrictions (private browsing / disabled storage).
    }
    gate.hidden = true;
    gate.classList.add('is-dismissed');
  }

  if (isDismissed()) {
    gate.hidden = true;
    gate.classList.add('is-dismissed');
  }

  var continueBtn = document.getElementById('cp-mobile-gate-continue');
  if (continueBtn) {
    continueBtn.addEventListener('click', dismissGate);
  }

  var copyBtn = document.getElementById('cp-mobile-copy-link');
  var copyStatus = document.getElementById('cp-mobile-copy-status');
  var copyTimer = null;

  function showCopiedFeedback() {
    if (!copyBtn) return;
    var label = copyBtn.querySelector('span');
    if (label) label.textContent = 'Link copied!';
    if (copyStatus) copyStatus.textContent = 'Desktop demo link copied to clipboard.';
    if (copyTimer) clearTimeout(copyTimer);
    copyTimer = setTimeout(function () {
      if (label) label.textContent = 'Copy desktop link';
      if (copyStatus) copyStatus.textContent = '';
    }, 2500);
  }

  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.className = 'cp-sr-only';
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand('copy');
      showCopiedFeedback();
    } catch (_err) {
      // Ignore copy failure on restricted contexts.
    }
    document.body.removeChild(ta);
  }

  if (copyBtn) {
    copyBtn.addEventListener('click', function () {
      var originUrl = (window.location && window.location.origin)
        ? window.location.origin + '/demo/'
        : '';
      var url = originUrl || gate.getAttribute('data-copy-url') || 'https://www.danielmherman.com/demo/';
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        navigator.clipboard.writeText(url).then(showCopiedFeedback, function () {
          fallbackCopy(url);
        });
      } else {
        fallbackCopy(url);
      }
    });
  }
})();
