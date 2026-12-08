/* Composer `@` lookup, `/` command menu state, and session-expiry handling. */

import test from 'node:test';
import assert from 'node:assert/strict';
import { JSDOM } from 'jsdom';

import { settle, source } from './support/page.mjs';

const COMMANDS = [
  { command: 'ehr', chip: 'summarize', description: 'Chart summary' },
  { command: 'pubmed', chip: 'literature', description: 'Search medical literature' },
  { command: 'meds', chip: 'meds', description: 'Discharge medications' },
  { command: 'drugs', chip: 'meds', hidden: true, description: 'Alias of /meds' },
];

function bootComposer({ fetchImpl }) {
  const html = `<!doctype html><html><body>
    <form id="cp-ask" data-lookup-url="/demo/a2ui/patients/">
      <span id="cp-patient-pill" hidden><span id="cp-patient-label"></span><button type="button" id="cp-patient-clear"></button></span>
      <textarea id="cp-ask-input" rows="1"></textarea>
      <input type="hidden" id="cp-patient-id" name="hadm_id" value="">
      <input type="hidden" id="cp-command-intent" name="chip" value="">
      <ul id="cp-patient-list" hidden></ul>
      <ul id="cp-command-list" hidden></ul>
    </form>
    <script id="cp-command-data" type="application/json">${JSON.stringify(COMMANDS)}</script>
  </body></html>`;

  const dom = new JSDOM(html, {
    url: 'https://danielmherman.test/demo/a2ui/',
    runScripts: 'outside-only',
  });
  const { window } = dom;
  window.TextDecoder = TextDecoder;
  window.AbortController = AbortController;
  window.fetch = fetchImpl;

  window.eval(source('copilot_composer.js'));
  window.eval(source('copilot_ask.js'));
  return window;
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function typeInto(window, value) {
  const input = window.document.getElementById('cp-ask-input');
  input.value = value;
  input.setSelectionRange(value.length, value.length);
  input.dispatchEvent(new window.Event('input', { bubbles: true }));
  return input;
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

test('@ lookup shows searching status immediately and then renders matches', async () => {
  const pending = deferred();
  const window = bootComposer({
    fetchImpl: () => pending.promise,
  });

  typeInto(window, '@pe');
  await wait(330);

  const list = window.document.getElementById('cp-patient-list');
  assert.equal(list.hidden, false);
  assert.match(list.textContent, /Searching patients/);

  pending.resolve({
    ok: true,
    status: 200,
    redirected: false,
    headers: { get: () => 'application/json' },
    json: async () => ({
      results: [{ hadm_id: 101, display_name: 'Petra Stone', meta: '64F' }],
    }),
  });
  await settle();
  await settle();

  assert.equal(list.hidden, false);
  assert.match(list.textContent, /Petra Stone/);
});

test('@ lookup surfaces session expiry when redirected to HTML login page', async () => {
  const window = bootComposer({
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      redirected: true,
      headers: { get: () => 'text/html; charset=utf-8' },
      json: async () => { throw new Error('unexpected json'); },
    }),
  });

  typeInto(window, '@pe');
  await wait(330);
  await settle();

  const list = window.document.getElementById('cp-patient-list');
  assert.equal(list.hidden, false);
  assert.match(list.textContent, /Your session expired/);
});

test('@ lookup surfaces server errors and stays closed if user cleared @ mid-flight', async () => {
  const failing = bootComposer({
    fetchImpl: async () => ({
      ok: false,
      status: 500,
      redirected: false,
      headers: { get: () => 'application/json' },
    }),
  });
  typeInto(failing, '@pe');
  await wait(330);
  await settle();
  const list = failing.document.getElementById('cp-patient-list');
  assert.equal(list.hidden, false);
  assert.match(list.textContent, /Could not load patients/);

  const slow = deferred();
  const cleared = bootComposer({
    fetchImpl: () => slow.promise,
  });
  typeInto(cleared, '@pe');
  await wait(330);
  // User clears `@` before server responds.
  typeInto(cleared, '');
  slow.resolve({
    ok: true,
    status: 200,
    redirected: false,
    headers: { get: () => 'application/json' },
    json: async () => ({
      results: [{ hadm_id: 101, display_name: 'Petra Stone', meta: '64F' }],
    }),
  });
  await settle();
  await settle();
  assert.equal(cleared.document.getElementById('cp-patient-list').hidden, true);
});

test('/ menu fills /ehr on Enter and strips /ehr cleanly on submit', () => {
  const window = bootComposer({ fetchImpl: async () => ({}) });
  const form = window.document.getElementById('cp-ask');
  const intent = window.document.getElementById('cp-command-intent');
  const input = typeInto(window, '/');

  input.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  assert.equal(input.value, '/ehr');
  assert.equal(intent.value, 'summarize');
  assert.equal(form.getAttribute('data-command'), '/ehr');

  form.addEventListener('submit', (e) => e.preventDefault());
  form.dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
  assert.equal(intent.value, 'summarize');
  assert.equal(input.value, '');
});

test('editing away an armed /command clears intent and data-command before submit', () => {
  const window = bootComposer({ fetchImpl: async () => ({}) });
  const form = window.document.getElementById('cp-ask');
  const intent = window.document.getElementById('cp-command-intent');
  typeInto(window, '/');

  const option = window.document.querySelector('#cp-command-list .cp-command');
  option.dispatchEvent(new window.MouseEvent('mousedown', { bubbles: true, cancelable: true }));
  assert.equal(intent.value, 'summarize');
  assert.equal(form.getAttribute('data-command'), '/ehr');

  const input = typeInto(window, 'What is her INR?');
  assert.equal(intent.value, '');
  assert.equal(form.getAttribute('data-command'), null);
  assert.equal(input.value, 'What is her INR?');
});

test('appending a topic after armed /pubmed preserves chip and strips /pubmed prefix on submit', () => {
  const window = bootComposer({ fetchImpl: async () => ({}) });
  const form = window.document.getElementById('cp-ask');
  const intent = window.document.getElementById('cp-command-intent');
  const input = typeInto(window, '/pubmed');

  input.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  assert.equal(intent.value, 'literature');
  assert.equal(input.value, '/pubmed');

  typeInto(window, '/pubmed heart failure');
  assert.equal(intent.value, 'literature');

  form.addEventListener('submit', (e) => e.preventDefault());
  form.dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
  assert.equal(intent.value, 'literature');
  assert.equal(input.value, 'heart failure');
});

test('CopilotAsk.run reports session expiry on HTML redirect or 403 HTML', async () => {
  let reported = [];
  const makeHandlers = () => ({
    stage() {},
    prose() {},
    remaining() {},
    error(msg) { reported.push(msg); },
    threadGone() {},
  });

  const redirectedWindow = bootComposer({
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      redirected: true,
      headers: { get: () => 'text/html' },
      body: null,
    }),
  });
  const res1 = await redirectedWindow.CopilotAsk.run(
    { askUrl: '/demo/a2ui/ask/', csrfToken: 't', hadmId: 1, asked: 'test' },
    makeHandlers(),
  );
  assert.equal(res1.payload, null);
  assert.match(reported[0], /Your session expired/);

  reported = [];
  const forbiddenWindow = bootComposer({
    fetchImpl: async () => ({
      ok: false,
      status: 403,
      redirected: false,
      headers: { get: () => 'text/html; charset=utf-8' },
      json: async () => { throw new Error('html'); },
    }),
  });
  const res2 = await forbiddenWindow.CopilotAsk.run(
    { askUrl: '/demo/a2ui/ask/', csrfToken: 't', hadmId: 1, asked: 'test' },
    makeHandlers(),
  );
  assert.equal(res2.payload, null);
  assert.match(reported[0], /Your session expired/);
});

test('bare @ immediately requests starter suggestions without waiting for two characters', async () => {
  const seen = [];
  const window = bootComposer({
    fetchImpl: async (url) => {
      seen.push(url);
      return {
        ok: true,
        status: 200,
        redirected: false,
        headers: { get: () => 'application/json' },
        json: async () => ({
          results: [{ hadm_id: 90000005, display_name: 'Alan Marchetti', meta: '62M' }],
        }),
      };
    },
  });

  typeInto(window, '@');
  await settle();
  await settle();

  assert.equal(seen[0], '/demo/a2ui/patients/?q=');
  const list = window.document.getElementById('cp-patient-list');
  assert.equal(list.hidden, false);
  assert.match(list.textContent, /Alan Marchetti/);
});
