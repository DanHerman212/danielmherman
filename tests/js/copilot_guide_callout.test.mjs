/* First-visit User Guide onboarding callout anchored to the hamburger menu. */

import test from 'node:test';
import assert from 'node:assert/strict';
import { JSDOM } from 'jsdom';

import { source } from './support/page.mjs';

const DISMISS_URL = '/demo/a2ui/onboarding/dismiss/';

function bootShell({ includeCallout = true, csrfToken = 'tok-123' } = {}) {
  const calls = [];
  const calloutHtml = includeCallout
    ? `<div class="cp-guide-callout" id="cp-guide-callout" data-dismiss-url="${DISMISS_URL}">
         <button type="button" id="cp-guide-callout-dismiss">Dismiss</button>
         <a id="cp-guide-callout-continue" href="/demo/guide/">Continue</a>
       </div>`
    : '';

  const html = `<!doctype html><html><body>
    <div class="cp-menu-anchor">
      <button type="button" id="cp-menu-btn" aria-expanded="false" aria-controls="cp-menu">Menu</button>
      <div class="cp-menu" id="cp-menu" hidden>
        <a href="/demo/guide/">Demo User Guide</a>
      </div>
      ${calloutHtml}
    </div>
    <form id="cp-ask" data-submit="live">
      ${csrfToken ? `<input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}">` : ''}
    </form>
  </body></html>`;

  const dom = new JSDOM(html, {
    url: 'https://danielmherman.test/demo/a2ui/',
    runScripts: 'outside-only',
  });
  const { window } = dom;
  window.fetch = async (url, options) => {
    calls.push({ url, options });
    return { ok: true, status: 204 };
  };

  window.eval(source('copilot_shell.js'));
  return { window, calls };
}

test('clicking Dismiss hides the callout and POSTs with CSRF token', () => {
  const { window, calls } = bootShell();
  const callout = window.document.getElementById('cp-guide-callout');

  window.document.getElementById('cp-guide-callout-dismiss').click();

  assert.equal(callout.hidden, true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, DISMISS_URL);
  assert.equal(calls[0].options.method, 'POST');
  assert.equal(calls[0].options.credentials, 'same-origin');
  assert.equal(calls[0].options.keepalive, true);
  assert.equal(calls[0].options.headers['X-CSRFToken'], 'tok-123');
});

test('clicking Continue hides the callout, POSTs dismissal, and allows native link navigation', () => {
  const { window, calls } = bootShell();
  const callout = window.document.getElementById('cp-guide-callout');
  const continueLink = window.document.getElementById('cp-guide-callout-continue');

  const clickEvent = new window.MouseEvent('click', { bubbles: true, cancelable: true });
  continueLink.dispatchEvent(clickEvent);

  assert.equal(clickEvent.defaultPrevented, false);
  assert.equal(callout.hidden, true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, DISMISS_URL);
});

test('opening the hamburger menu auto-dismisses the callout once and toggles the menu', () => {
  const { window, calls } = bootShell();
  const callout = window.document.getElementById('cp-guide-callout');
  const menuBtn = window.document.getElementById('cp-menu-btn');
  const menu = window.document.getElementById('cp-menu');

  menuBtn.click();
  assert.equal(callout.hidden, true);
  assert.equal(menu.hidden, false);
  assert.equal(menuBtn.getAttribute('aria-expanded'), 'true');
  assert.equal(calls.length, 1);

  menuBtn.click();
  assert.equal(menu.hidden, true);
  assert.equal(calls.length, 1);
});

test('pressing Escape hides the callout and POSTs dismissal once', () => {
  const { window, calls } = bootShell();
  const callout = window.document.getElementById('cp-guide-callout');

  window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

  assert.equal(callout.hidden, true);
  assert.equal(calls.length, 1);

  window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  assert.equal(calls.length, 1);
});

test('menu button toggles cleanly without errors or fetch calls when callout is absent', () => {
  const { window, calls } = bootShell({ includeCallout: false });
  const menuBtn = window.document.getElementById('cp-menu-btn');
  const menu = window.document.getElementById('cp-menu');

  menuBtn.click();
  assert.equal(menu.hidden, false);
  assert.equal(menuBtn.getAttribute('aria-expanded'), 'true');
  assert.equal(calls.length, 0);

  menuBtn.click();
  assert.equal(menu.hidden, true);
  assert.equal(calls.length, 0);
});
