/* Enterprise Clinical Copilot — the composer's `@` patient selector.

   Typing `@` opens a lookup over the local patient table. Choosing a row pins
   that admission to the composer as a pill beside the input, and clears the `@…`
   text that produced it.

   The chosen admission lives in the form's hidden `hadm_id` field rather than in
   this module's memory, so the value a submit will carry is the value in the DOM:
   one source of truth, inspectable, and assertable without this script running.

   Nothing is sent yet. The ask bar still cancels its submit; this wires the entry
   point that the ask path will read when it is wired.

   Plain JavaScript, deliberately: the component framework in this project is the
   A2UI renderer's, and it is reserved for agent-composed canvas messages. The
   shell's chrome is not a component tree and gains nothing from becoming one. */
(function () {
  'use strict';

  var form = document.getElementById('cp-ask');
  var input = document.getElementById('cp-ask-input');
  var list = document.getElementById('cp-patient-list');
  var pill = document.getElementById('cp-patient-pill');
  var label = document.getElementById('cp-patient-label');
  var clearButton = document.getElementById('cp-patient-clear');
  var hiddenId = document.getElementById('cp-patient-id');
  var commandList = document.getElementById('cp-command-list');
  var intentField = document.getElementById('cp-command-intent');
  var commandData = document.getElementById('cp-command-data');
  if (!form || !input || !list || !pill || !label || !hiddenId) return;

  var lookupUrl = form.getAttribute('data-lookup-url');
  if (!lookupUrl) return;

  var DEBOUNCE_MS = 300;
  var MIN_CHARS = 2;
  var NOTHING_FOUND = 'No patient matches that name.';
  var SEARCHING = 'Searching patients\u2026';
  var SESSION_EXPIRED = 'Your session expired. Refresh the page to sign in again.';
  var LOOKUP_FAILED = 'Could not load patients. Please try again.';

  var results = [];
  var active = -1;
  var timer = null;
  var inFlight = null;

  function isSessionExpired(response) {
    if (response.status === 401 || response.status === 403 || response.redirected) {
      return true;
    }
    var contentType = response.headers && typeof response.headers.get === 'function'
      ? (response.headers.get('content-type') || '')
      : '';
    return contentType.indexOf('text/html') !== -1;
  }

  function renderStatus(message) {
    list.textContent = '';
    var status = document.createElement('li');
    status.className = 'cp-patient-empty';
    status.textContent = message;
    list.appendChild(status);
    results = [];
    active = -1;
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    input.removeAttribute('aria-activedescendant');
  }

  function close() {
    list.hidden = true;
    list.textContent = '';
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
    results = [];
    active = -1;
  }

  // The `@` token immediately before the caret. Anchored to the caret, so an `@`
  // earlier in the sentence is not reopened by editing the text after it.
  function tokenBeforeCaret() {
    var upto = input.value.slice(0, input.selectionStart);
    var match = upto.match(/(?:^|\s)@([^@\s]*)$/);
    return match ? match[1] : null;
  }

  // Take the `@token` back out of the input, now that the pill says it instead.
  function consumeToken() {
    var upto = input.value.slice(0, input.selectionStart);
    var match = upto.match(/(?:^|\s)@([^@\s]*)$/);
    if (!match) return;
    var start = input.selectionStart - match[1].length - 1;
    input.value = input.value.slice(0, start) + input.value.slice(input.selectionStart);
    input.setSelectionRange(start, start);
  }

  function render() {
    list.textContent = '';

    if (!results.length) {
      var empty = document.createElement('li');
      empty.className = 'cp-patient-empty';
      empty.textContent = NOTHING_FOUND;
      list.appendChild(empty);
    } else {
      results.forEach(function (row, index) {
        var item = document.createElement('li');
        item.className = 'cp-patient';
        item.id = 'cp-patient-option-' + index;
        item.setAttribute('role', 'option');
        item.setAttribute('aria-selected', index === active ? 'true' : 'false');

        var name = document.createElement('span');
        name.className = 'cp-patient-name';
        name.textContent = row.display_name;

        var meta = document.createElement('span');
        meta.className = 'cp-patient-meta';
        meta.textContent = row.meta;

        item.appendChild(name);
        item.appendChild(meta);
        // mousedown rather than click: moving focus to the input on blur would
        // tear the list down before a click could land on it.
        item.addEventListener('mousedown', function (event) {
          event.preventDefault();
          choose(index);
        });
        list.appendChild(item);
      });
    }

    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    if (active >= 0) {
      input.setAttribute('aria-activedescendant', 'cp-patient-option-' + active);
    }
  }

  function choose(index) {
    var row = results[index];
    if (!row) return;
    hiddenId.value = row.hadm_id;
    label.textContent = '@' + row.display_name;
    pill.hidden = false;
    consumeToken();
    close();
    input.focus();
  }

  function clearPatient() {
    hiddenId.value = '';
    label.textContent = '';
    pill.hidden = true;
    input.focus();
  }

  function lookup(query) {
    // One request in flight at a time: a slow reply for `and` must not land after
    // the reply for `andre` and overwrite it.
    if (inFlight) inFlight.abort();
    var controller = new AbortController();
    inFlight = controller;
    renderStatus(SEARCHING);

    fetch(lookupUrl + '?q=' + encodeURIComponent(query), { signal: controller.signal })
      .then(function (response) {
        if (controller.signal.aborted) return null;
        if (isSessionExpired(response)) {
          renderStatus(SESSION_EXPIRED);
          return null;
        }
        if (!response.ok) {
          renderStatus(LOOKUP_FAILED);
          return null;
        }
        return response.json();
      })
      .then(function (payload) {
        if (!payload || controller.signal.aborted) return;
        results = payload.results || [];
        active = results.length ? 0 : -1;
        render();
      })
      .catch(function (error) {
        if (controller.signal.aborted || (error && error.name === 'AbortError')) return;
        renderStatus(LOOKUP_FAILED);
      });
  }

  input.addEventListener('input', function () {
    var query = tokenBeforeCaret();
    if (query === null || (query.length > 0 && query.length < MIN_CHARS)) {
      window.clearTimeout(timer);
      if (inFlight) {
        inFlight.abort();
        inFlight = null;
      }
      close();
      return;
    }
    window.clearTimeout(timer);
    if (query === '') {
      lookup('');
      return;
    }
    timer = window.setTimeout(function () {
      lookup(query);
    }, DEBOUNCE_MS);
  });

  input.addEventListener('keydown', function (event) {
    if (list.hidden) {
      // Nothing of ours open: Escape clears a patient that is already pinned —
      // but not while the command menu is showing, because it owns the key then.
      if (event.key === 'Escape' && !pill.hidden
          && (!commandList || commandList.hidden)) {
        clearPatient();
      }
      return;
    }

    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (!results.length) return;
      var step = event.key === 'ArrowDown' ? 1 : -1;
      active = (active + step + results.length) % results.length;
      render();
      return;
    }

    if (event.key === 'Enter' && active >= 0) {
      event.preventDefault();
      choose(active);
      return;
    }

    if (event.key === 'Escape') {
      event.preventDefault();
      close();
    }
  });

  // A click outside the bar dismisses the list, the way the shell's menus do.
  document.addEventListener('click', function (event) {
    if (list.hidden) return;
    if (form.contains(event.target)) return;
    close();
  });

  if (clearButton) clearButton.addEventListener('click', clearPatient);

  // ---------- the `/` command menu ----------
  //
  // The list is fixed, so unlike the patient lookup there is no request, no
  // debounce and no race. An armed command is held in two places, and neither is a
  // chip (UX ruling 2026-10-13): the hidden field carries the intent name to the
  // server, and the typed `/command` stays in the box as the reader's confirmation.
  // The pill that used to show it was the last chip in the input container.

  var commands = [];
  try {
    commands = JSON.parse(commandData.textContent) || [];
  } catch (error) {
    commands = [];
  }

  /* The commands the `/` menu offers, which is not every command that exists.

     `/drugs` and `/drug` are aliases of `/meds`, hidden so the menu keeps its four
     macros. Hidden rather than removed, and the difference is exactly what `commands`
     above still holds — the submit handler resolves a TYPED `/drugs` against the full
     list, so the alias works for a reader who types it.

     `/risk` was the first entry to carry this flag and is no longer in the list at all:
     the command was retired on 2026-10-26, and `/ehr` carries the estimate beside the
     summary that explains it. A hidden command that exists and a command that does not
     are different states, and only one of them resolves. */
  function offered() {
    return commands.filter(function (entry) { return !entry.hidden; });
  }

  var matches = [];
  var commandActive = -1;

  function closeCommands() {
    if (!commandList) return;
    commandList.hidden = true;
    commandList.textContent = '';
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
    matches = [];
    commandActive = -1;
  }

  function renderCommands() {
    commandList.textContent = '';

    matches.forEach(function (entry, index) {
      var item = document.createElement('li');
      item.className = 'cp-command';
      item.id = 'cp-command-option-' + index;
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', index === commandActive ? 'true' : 'false');

      var name = document.createElement('span');
      name.className = 'cp-command-name';
      name.textContent = '/' + entry.command;

      var description = document.createElement('span');
      description.className = 'cp-command-desc';
      description.textContent = entry.description;

      item.appendChild(name);
      item.appendChild(description);
      item.addEventListener('mousedown', function (event) {
        event.preventDefault();
        chooseCommand(index);
      });
      commandList.appendChild(item);
    });

    commandList.hidden = !matches.length;
    input.setAttribute('aria-expanded', matches.length ? 'true' : 'false');
    if (commandActive >= 0) {
      input.setAttribute('aria-activedescendant', 'cp-command-option-' + commandActive);
    }
  }

  function clearArmedCommand() {
    intentField.value = '';
    form.removeAttribute('data-command');
  }

  function chooseCommand(index) {
    var entry = matches[index];
    if (!entry) return;
    intentField.value = entry.chip;
    // The chosen command is also published for the record the canvas prints above the
    // answer ("@Cynthia Petrov - /pubmed - …"). Writing the full `/command` into the box
    // replaces a bare `/` so submit-time stripping and display stay in sync.
    form.setAttribute('data-command', '/' + entry.command);
    input.value = '/' + entry.command;
    input.setSelectionRange(input.value.length, input.value.length);
    autosize();
    closeCommands();
    input.focus();
  }

  if (commandList && intentField && commandData) {
    input.addEventListener('input', function () {
      var armed = form.getAttribute('data-command');
      if (intentField.value && armed) {
        var trimmed = input.value.replace(/^\s+/, '');
        var stillArmed = trimmed === armed
          || trimmed.indexOf(armed + ' ') === 0
          || trimmed.indexOf(armed + '\t') === 0
          || trimmed.indexOf(armed + '\n') === 0;
        if (!stillArmed) clearArmedCommand();
      }
      // A command is the whole of the input: a slash and then letters, nothing
      // else. A slash mid-sentence is a path or a ratio, not a command.
      var typed = /^\/([a-zA-Z]*)$/.exec(input.value);
      if (!typed) {
        closeCommands();
        return;
      }
      var prefix = typed[1].toLowerCase();
      matches = offered().filter(function (entry) {
        return entry.command.indexOf(prefix) === 0;
      });
      commandActive = matches.length ? 0 : -1;
      renderCommands();
    });

    input.addEventListener('keydown', function (event) {
      if (commandList.hidden) return;

      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (!matches.length) return;
        var step = event.key === 'ArrowDown' ? 1 : -1;
        commandActive = (commandActive + step + matches.length) % matches.length;
        renderCommands();
        return;
      }

      if (event.key === 'Enter' && commandActive >= 0) {
        event.preventDefault();
        chooseCommand(commandActive);
        return;
      }

      if (event.key === 'Escape') {
        event.preventDefault();
        closeCommands();
      }
    });

    document.addEventListener('click', function (event) {
      if (commandList.hidden) return;
      if (form.contains(event.target)) return;
      closeCommands();
    });

    // A command goes over the wire as `chip` — the intent the server routes on — and
    // never as text inside the question. Two ways in, one payload:
    //
    //   * picked from the `/` menu: the intent field already holds the chip;
    //   * typed by hand, e.g. `/pubmed risk of readmission`: the menu never opened,
    //     because it opens only for a bare `/letters`, so the chip is derived here
    //     from the leading token before anything reads the field.
    //
    // Typed commands used to travel as plain text with no chip, which the request
    // could only resolve by inference: "/pubmed risk of readmission" reached the
    // agent as free text and the word *risk* settled it (observed 2026-10-13). One
    // explicit intent removes the guess.
    //
    // The `/command` token then comes off the question, because for a command that
    // takes the caller's words those words ARE the question: a PubMed topic of
    // "/pubmed risk of readmission" searches for the literal token. The command is
    // not lost by removing it — it is in `chip`, and the record printed above the
    // answer shows it from `data-command`.
    form.addEventListener('submit', function () {
      var typed = /^\/([a-zA-Z]+)(?:\s+([\s\S]*))?$/.exec(input.value.trim());
      if (!intentField.value && typed) {
        var entry = commands.filter(function (candidate) {
          return candidate.command === typed[1].toLowerCase();
        })[0];
        if (entry) {
          intentField.value = entry.chip;
          form.setAttribute('data-command', '/' + entry.command);
        }
      }
      if (intentField.value) {
        input.value = input.value.replace(/^\s*\/[a-zA-Z]*\s*/, '');
      }
    });

    // A command is sent once. The canvas asks for this after it has read the intent,
    // so the intent is cleared by the send rather than by a timer: leaving it armed
    // makes the next typed question arrive as a command AND a question, which the
    // server refuses (it can only answer one of the two). The patient pill is
    // untouched — the admission is what the next question is about.
    form.addEventListener('cp:command-consumed', clearArmedCommand);
  }

  // ---------- the box's own height, and what Enter does ----------
  //
  // The composer is a `<textarea>` rather than an `<input>`, which is what lets a long
  // clinical question wrap and stay readable while it is being written instead of
  // scrolling sideways out of sight. Two consequences arrive with that change and
  // neither is free: a textarea does not size itself to its content, and it does not
  // submit on Enter.

  var composerCeiling = parseFloat(window.getComputedStyle(input).maxHeight) || 200;

  /* The height of an empty box, measured once. Held rather than recomputed because the
     empty box is the only moment its natural height is what the stylesheet says it is:
     afterwards it is whatever the last measurement left behind. */
  var composerBaseline = input.offsetHeight;

  function autosize() {
    // An empty box is one line, whatever its placeholder does. Sizing from
    // `scrollHeight` first would let a placeholder long enough to wrap set the height of
    // a box that is holding nothing — and on a narrow viewport this one wraps.
    var empty = !input.value;
    form.classList.toggle('is-empty', empty);
    if (empty) {
      input.style.height = '';
      input.style.overflowY = 'hidden';
      form.classList.remove('is-multiline');
      return;
    }
    input.style.height = 'auto';
    var wanted = Math.min(input.scrollHeight, composerCeiling);
    input.style.height = wanted + 'px';
    // Past the ceiling the box scrolls instead of growing, so the composer can never
    // take the feed's height away from the answer it is asking about.
    input.style.overflowY = input.scrollHeight > composerCeiling ? 'auto' : 'hidden';
    // The bar is a pill while it holds one line, and a tall pill is a lozenge: the class
    // relaxes the radius and drops the controls to the baseline once the text wraps.
    form.classList.toggle('is-multiline',
                          composerBaseline > 0 && wanted > composerBaseline + 1);
  }

  // The class is applied here rather than in the template so that it cannot disagree
  // with the value the sizing was computed from.
  autosize();
  input.addEventListener('input', autosize);

  /* Enter sends, Shift+Enter breaks the line — the opposite of what a `<textarea>` does
     on its own, and the reason this handler exists at all.

     It is bound to the form rather than to the box so that it runs after the `@` and
     `/` menus have had their say: both claim Enter while they are open, and both mark
     the event handled. Reading `defaultPrevented` is what stops a question being sent
     at the moment the reader was still choosing the patient it is about. */
  form.addEventListener('keydown', function (event) {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    if (event.defaultPrevented) return;
    event.preventDefault();
    form.requestSubmit();
  });
})();
