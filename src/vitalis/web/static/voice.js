// Speech for the Log page. Progressive: the page works without it.
// The microphone is only offered on localhost or 127.0.0.1. The recording goes to this app's own
// /voice route and comes back as words in the box. It is never sent on by itself: the person reads and fixes the
// words, ticks every number, dose and time, and presses the send button.
(function () {
  "use strict";

  var panel = document.getElementById("voice-panel");
  var button = document.getElementById("voice-button");
  var textarea = document.getElementById("voice-text");
  var form = document.getElementById("voice-form");
  if (!panel || !button || !textarea || !form) {
    return;
  }
  var status = document.getElementById("voice-status");
  var chipList = document.getElementById("voice-chips");
  var held = document.getElementById("voice-held");
  var submit = document.getElementById("voice-submit");
  var tokenField = form.querySelector('input[name="csrf_token"]');
  var MAX_MS = 60000;
  var MIME_CHOICES = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];

  var recorder = null;
  var stream = null;
  var pieces = [];
  var timer = null;
  var refreshTimer = null;
  var recording = false;
  var starting = false;
  var pendingStop = false;
  var ticked = {};
  var unsure = [];

  panel.hidden = false;
  updateGate();

  function say(text) {
    status.textContent = text;
  }

  function isLocal() {
    var host = window.location.hostname;
    return host === "localhost" || host === "127.0.0.1";
  }

  function token() {
    return tokenField ? tokenField.value : "";
  }

  function disable(message) {
    button.disabled = true;
    say(message);
  }

  function updateGate() {
    var open = textarea.value.trim() === "";
    var boxes = chipList.querySelectorAll('input[type="checkbox"]');
    boxes.forEach(function (box) {
      if (!box.checked) {
        open = true;
      }
    });
    submit.disabled = open;
  }

  function showChips(chips) {
    chipList.textContent = "";
    chips.forEach(function (chip) {
      var li = document.createElement("li");
      var quote = document.createElement("span");
      quote.className = "quote";
      quote.textContent = chip.text;
      var note = document.createElement("span");
      note.textContent = " " + chip.question;
      li.appendChild(quote);
      li.appendChild(note);
      if (chip.needs_confirm) {
        var label = document.createElement("label");
        label.className = "check";
        var box = document.createElement("input");
        box.type = "checkbox";
        box.name = "ack";
        box.value = chip.key;
        box.checked = ticked[chip.key] === true;
        box.addEventListener("change", function () {
          ticked[chip.key] = box.checked;
          updateGate();
        });
        label.appendChild(box);
        label.appendChild(document.createTextNode(" Looks right"));
        li.appendChild(label);
      }
      chipList.appendChild(li);
    });
    updateGate();
  }

  function showHeld(cards) {
    held.textContent = "";
    cards.forEach(function (card) {
      var box = document.createElement("div");
      box.className = card.alert ? "card card-emergency" : "card";
      var p = document.createElement("p");
      p.textContent = card.text;
      box.appendChild(p);
      if (card.number) {
        var big = document.createElement("p");
        big.className = "big-number";
        big.textContent = card.number;
        box.appendChild(big);
      }
      if (card.lines && card.lines.length) {
        var ul = document.createElement("ul");
        card.lines.forEach(function (line) {
          var li = document.createElement("li");
          li.textContent = line;
          ul.appendChild(li);
        });
        box.appendChild(ul);
      }
      (card.buttons || []).forEach(function (b) {
        var href = String(b.href || "");
        if (href.charAt(0) === "/" && href.charAt(1) !== "/") {
          var a = document.createElement("a");
          a.href = href;
          a.textContent = b.label;
          var wrap = document.createElement("p");
          wrap.appendChild(a);
          box.appendChild(wrap);
        }
      });
      held.appendChild(box);
    });
    if (!cards.length) {
      var fallback = document.createElement("p");
      fallback.textContent = "Your words were not kept. Please read the Safety page.";
      held.appendChild(fallback);
    }
    held.hidden = false;
  }

  function showText(data) {
    held.hidden = true;
    held.textContent = "";
    var existing = textarea.value.trim();
    textarea.value = existing ? existing + "\n" + data.text : data.text;
    unsure = (data.chips || []).filter(function (chip) { return chip.kind === "unsure"; });
    refreshChips(data.chips || []);
    say("Heard. Read the words, fix anything wrong, tick every number, dose and time, then press send.");
    textarea.focus();
  }

  function refreshChips(known) {
    if (known) {
      showChips(known);
      return;
    }
    var body = new URLSearchParams();
    body.set("text", textarea.value);
    fetch("/voice/chips", {
      method: "POST",
      headers: { "X-CSRF-Token": token(), "Content-Type": "application/x-www-form-urlencoded" },
      body: body,
      credentials: "same-origin"
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var keep = unsure.filter(function (chip) { return textarea.value.indexOf(chip.text) !== -1; });
        showChips((data.chips || []).concat(keep));
      })
      .catch(function () {
        say("The list of numbers could not be refreshed. Send stays off until it can.");
        submit.disabled = true;
      });
  }

  // Some refusals (an old page, a recording that is too large, a crash) come back as a page, not as JSON.
  function refusal(status) {
    if (status === 403) {
      return "This page was open too long. Reload it and record again, or type instead.";
    }
    if (status === 413) {
      return "That recording is too large. Record a shorter one, or type instead.";
    }
    return "Voice did not work (error " + status + "). Type instead.";
  }

  function handle(response) {
    return response.json().catch(function () {
      return { status: "error", message: response.ok ? "" : refusal(response.status) };
    }).then(function (data) {
      if (data.status === "ok") {
        showText(data);
      } else if (data.status === "held") {
        textarea.value = "";
        chipList.textContent = "";
        ticked = {};
        unsure = [];
        say("");
        showHeld(data.cards || []);
      } else if (data.status === "empty") {
        say(data.message);
      } else {
        say(data.message || "Voice did not work. Type instead.");
      }
      updateGate();
    });
  }

  function send(blob) {
    say("Turning speech into text on this computer...");
    var headers = { "Content-Type": blob.type || "audio/webm", "X-CSRF-Token": token() };
    fetch("/voice", { method: "POST", headers: headers, body: blob, credentials: "same-origin" })
      .then(handle)
      .catch(function () {
        say("Voice did not work. Type instead.");
        textarea.focus();
      });
  }

  textarea.addEventListener("input", function () {
    updateGate();
    if (refreshTimer) {
      window.clearTimeout(refreshTimer);
    }
    submit.disabled = true;
    refreshTimer = window.setTimeout(function () { refreshChips(null); }, 400);
  });

  if (!isLocal()) {
    disable("The microphone is only used when this page is open at localhost or 127.0.0.1. Open it there, or type instead.");
    return;
  }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof window.MediaRecorder === "undefined") {
    disable("This browser cannot record audio here. Type instead.");
    return;
  }

  fetch("/voice/status", { credentials: "same-origin" })
    .then(function (r) { return r.json(); })
    .then(function (info) {
      if (!info.available) {
        disable(info.message || "Voice is not set up.");
      }
    })
    .catch(function () { /* the first recording will report any problem */ });

  function pickMime() {
    for (var i = 0; i < MIME_CHOICES.length; i += 1) {
      if (window.MediaRecorder.isTypeSupported(MIME_CHOICES[i])) {
        return MIME_CHOICES[i];
      }
    }
    return "";
  }

  function setPressed(on) {
    button.setAttribute("aria-pressed", on ? "true" : "false");
    button.textContent = on ? "Stop recording" : "Start recording";
  }

  function release() {
    if (timer) {
      window.clearTimeout(timer);
      timer = null;
    }
    if (stream) {
      stream.getTracks().forEach(function (track) { track.stop(); });
      stream = null;
    }
    recording = false;
    setPressed(false);
  }

  function stop() {
    if (starting) {
      pendingStop = true;
      return;
    }
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
    }
  }

  function start() {
    if (recording || starting) {
      return;
    }
    starting = true;
    pendingStop = false;
    say("Asking the browser for the microphone...");
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (media) {
      starting = false;
      stream = media;
      pieces = [];
      var mime = pickMime();
      recorder = mime ? new window.MediaRecorder(media, { mimeType: mime }) : new window.MediaRecorder(media);
      recorder.addEventListener("dataavailable", function (event) {
        if (event.data && event.data.size > 0) {
          pieces.push(event.data);
        }
      });
      recorder.addEventListener("stop", function () {
        var type = recorder.mimeType || mime || "audio/webm";
        release();
        send(new Blob(pieces, { type: type }));
        pieces = [];
      });
      recorder.start();
      recording = true;
      setPressed(true);
      say("Recording. Press the button again to stop.");
      timer = window.setTimeout(stop, MAX_MS);
      if (pendingStop) {
        stop();
      }
    }).catch(function (error) {
      starting = false;
      release();
      var name = error && error.name;
      if (name === "NotFoundError" || name === "OverconstrainedError") {
        say("No microphone was found. Type instead.");
      } else {
        say("The microphone is blocked. Allow it for this site in the browser's address bar, or type instead.");
      }
      textarea.focus();
    });
  }

  button.addEventListener("click", function () {
    if (recording || starting) {
      stop();
    } else {
      start();
    }
  });
})();
