(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var state = {
    csrf: "", email: null, account: "", mode: "login",
    subject: "", files: [], selected: Object.create(null),
    filesSeq: 0, askSeq: 0, askCtl: null, busy: false
  };

  function setMsg(el, text, ok) {
    el.textContent = text || "";
    el.classList.toggle("ok", !!ok);
  }
  function banner(text, isError) {
    var b = $("banner");
    b.textContent = text || "";
    b.classList.toggle("error", !!isError);
    b.hidden = !text;
  }
  function errText(e) {
    if (e && e.name === "AbortError") return "";
    return (e && e.message) || "Something went wrong. Try again.";
  }

  function api(method, url, body, opts) {
    opts = opts || {};
    var init = { method: method, credentials: "same-origin", headers: { "Accept": "application/json" } };
    if (method !== "GET") init.headers["X-CSRF-Token"] = state.csrf;
    if (body instanceof FormData) init.body = body;
    else if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    if (opts.signal) init.signal = opts.signal;
    return fetch(url, init).then(function (res) {
      return res.text().then(function (t) {
        var data = null;
        try { data = t ? JSON.parse(t) : null; } catch (x) { data = null; }
        if (!res.ok) {
          var d = data && data.detail, msg;
          if (typeof d === "string") msg = d;
          else if (Array.isArray(d)) msg = d.map(function (i) { return i && i.msg ? i.msg : ""; }).filter(Boolean).join(" ");
          if (!msg) msg = res.status === 403 ? "Your session expired. Reload the page and try again." : "Request failed (" + res.status + ").";
          var err = new Error(msg); err.status = res.status; throw err;
        }
        return data || {};
      });
    });
  }

  function lib() {
    if (!window.localLibrary) throw new Error("Local notes storage is unavailable in this browser.");
    return window.localLibrary;
  }

  // ---------- session / views ----------
  function loadSession() {
    return api("GET", "/api/session").then(function (s) {
      state.csrf = s.csrf || "";
      state.email = s.email || null;
      state.account = s.account_id || "";
      $("boot").hidden = true;
      if (s.message) banner(s.message, false);
      render(s);
    }).catch(function (e) {
      $("boot").hidden = true;
      banner("Could not load the workspace. " + errText(e), true);
    });
  }

  function render(s) {
    var recovery = !!s.recovery;
    $("auth-view").hidden = !!state.email || recovery;
    $("reset-view").hidden = !recovery;
    $("app-view").hidden = !state.email || recovery;
    $("account").hidden = !state.email;
    $("admin-inbox").hidden = !s.is_admin;
    if (state.email && state.account && !recovery) {
      initWorkspace();
    } else {
      resetWorkspace();
    }
  }

  function resetWorkspace() {
    state.subject = ""; state.files = []; state.selected = Object.create(null);
    $("question").value = ""; $("file-list").replaceChildren(); $("subject-select").replaceChildren();
    $("subject-new").value = ""; $("file-input").value = ""; $("upload-btn").disabled = true;
    $("upload-name").textContent = "PDF or TXT · up to 50 MB per file";
    ["subject-msg", "upload-msg", "ask-msg"].forEach(id => setMsg($(id), ""));
    state.filesSeq++; state.askSeq++;
    if (state.askCtl) state.askCtl.abort();
    clearAnswer();
  }

  // ---------- auth ----------
  function setMode(mode) {
    state.mode = mode;
    var reg = mode === "register";
    $("tab-login").setAttribute("aria-pressed", String(!reg));
    $("tab-register").setAttribute("aria-pressed", String(reg));
    $("auth-form-title").textContent = reg ? "Start your study shelf" : "Welcome back";
    $("auth-submit").textContent = reg ? "Create account" : "Sign in";
    $("auth-password").autocomplete = reg ? "new-password" : "current-password";
    $("auth-password-hint").hidden = !reg;
    setMsg($("auth-msg"), "");
  }
  $("tab-login").addEventListener("click", function () { setMode("login"); });
  $("tab-register").addEventListener("click", function () { setMode("register"); });

  function authCall(path, payload, msgEl, btn) {
    if (btn) btn.disabled = true;
    setMsg(msgEl, "Working…", true);
    return api("POST", "/api/auth/" + path, payload).then(function (r) {
      setMsg(msgEl, r.message || "Done.", true);
      return true;
    }).catch(function (e) {
      setMsg(msgEl, errText(e), false); return false;
    }).then(function (ok) {
      if (btn) btn.disabled = false; return ok;
    });
  }
  function emailValue() {
    var el = $("auth-email"), v = el.value.trim();
    var bad = !v || !el.checkValidity();
    el.setAttribute("aria-invalid", String(bad));
    if (bad) { setMsg($("auth-msg"), "Enter a valid email address."); el.focus(); return null; }
    return v;
  }
  $("auth-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var email = emailValue(); if (!email) return;
    var pw = $("auth-password").value;
    var pwEl = $("auth-password");
    if (!pw || (state.mode === "register" && pw.length < 8)) {
      pwEl.setAttribute("aria-invalid", "true");
      setMsg($("auth-msg"), state.mode === "register" ? "Use a password with at least 8 characters." : "Enter your password.");
      pwEl.focus(); return;
    }
    pwEl.setAttribute("aria-invalid", "false");
    var path = state.mode === "register" ? "register" : "login";
    authCall(path, { email: email, password: pw }, $("auth-msg"), $("auth-submit")).then(function (ok) {
      pwEl.value = "";
      if (ok && path === "login") { banner(""); return loadSession(); }
    });
  });
  $("forgot-btn").addEventListener("click", function () {
    var email = emailValue(); if (!email) return;
    authCall("forgot", { email: email }, $("auth-msg"));
  });
  $("resend-btn").addEventListener("click", function () {
    var email = emailValue(); if (!email) return;
    authCall("resend", { email: email }, $("auth-msg"));
  });
  $("reset-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var el = $("reset-password");
    if (el.value.length < 8) {
      el.setAttribute("aria-invalid", "true");
      setMsg($("reset-msg"), "Use a password with at least 8 characters."); el.focus(); return;
    }
    el.setAttribute("aria-invalid", "false");
    var p = { password: el.value };
    if (state.email) p.email = state.email;
    authCall("reset", p, $("reset-msg"), ev.target.querySelector("button[type=submit]")).then(function (ok) {
      el.value = "";
      if (ok) { banner("Password updated."); return loadSession(); }
    });
  });
  $("logout-btn").addEventListener("click", function () {
    var b = $("logout-btn"); b.disabled = true; clearAnswer();
    api("POST", "/api/auth/logout", {}).then(function () {
      location.replace("/");
    }).catch(function (e) { banner(errText(e), true); }).then(function () { b.disabled = false; });
  });

  // ---------- workspace ----------
  function initWorkspace() {
    loadSubjects();
  }

  function loadSubjects(select) {
    var owner = state.account;
    return Promise.resolve().then(function () { return lib().subjects(owner); }).then(function (list) {
      if (owner !== state.account) return;
      list = list || []; var sel = $("subject-select");
      sel.textContent = "";
      list.forEach(function (n) {
        var o = document.createElement("option"); o.value = n; o.textContent = n; sel.appendChild(o);
      });
      var want = select || state.subject;
      state.subject = list.indexOf(want) >= 0 ? want : (list[0] || "");
      sel.value = state.subject;
      sel.disabled = !list.length;
      if (!list.length) setMsg($("subject-msg"), "Add a subject to begin.", true);
      state.files = []; shelf.reset(); renderFiles(); loadFiles();
    }).catch(function (e) { setMsg($("subject-msg"), errText(e)); });
  }

  $("subject-select").addEventListener("change", function (e) {
    state.subject = e.target.value; state.files = []; shelf.reset(); renderFiles();
    $("question").value = ""; $("file-input").value = ""; $("upload-btn").disabled = true; $("upload-name").textContent = "PDF or TXT · up to 50 MB per file"; setMsg($("upload-msg"), "");
    clearAnswer(); loadFiles();
  });
  $("subject-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var inp = $("subject-new"), name = inp.value.trim();
    if (!name) { setMsg($("subject-msg"), "Enter a subject name."); inp.focus(); return; }
    setMsg($("subject-msg"), "Adding…", true);
    var owner = state.account;
    Promise.resolve().then(function () { return lib().createSubject(owner, name); }).then(function (created) {
      if (owner !== state.account) return;
      inp.value = "";
      setMsg($("subject-msg"), "Added " + created + ".", true);
      clearAnswer();
      return loadSubjects(created);
    }).catch(function (e) { setMsg($("subject-msg"), errText(e)); });
  });

  function selSet() {
    return state.selected[state.subject] || (state.selected[state.subject] = {});
  }
  function selectedIds() {
    var s = selSet();
    return state.files.map(function (f) { return f.id; }).filter(function (id) { return s[id]; });
  }

  function loadFiles(autoSelectIds) {
    var seq = ++state.filesSeq, subject = state.subject, owner = state.account;
    if (!subject) { state.files = []; shelf.reset(); renderFiles(); return Promise.resolve(); }
    return Promise.resolve().then(function () { return lib().files(owner, subject); }).then(function (docs) {
      if (seq !== state.filesSeq || subject !== state.subject || owner !== state.account) return; // stale
      var files = docs || [], s = selSet(), known = {};
      files.forEach(function (f) {
        known[f.id] = true;
      });
      Object.keys(s).forEach(function (k) { if (!known[k]) delete s[k]; });
      (autoSelectIds || []).forEach(function (id) { if (known[id]) s[id] = true; });
      state.files = files;
      renderFiles();
    }).catch(function (e) {
      if (seq !== state.filesSeq) return;
      setMsg($("upload-msg"), "Could not load files. " + errText(e)); // keep prior list and selection
    });
  }

  const shelf = createShelf((id, checked) => {
    if (checked) selSet()[id] = true; else delete selSet()[id];
    updateCounts(); clearAnswer();
  });
  function renderFiles() { shelf.render(state.files, selSet()); updateCounts(); }
  function updateCounts() {
    var n = selectedIds().length, t = state.files.length;
    $("files-count").textContent = n + " of " + t + " selected";
    $("lib-toggle-count").textContent = n + " selected";
    $("ask-btn").disabled = !!state.askCtl || !n || !$("question").value.trim();

  }
  function setAll(on) {
    var s = selSet();
    state.files.forEach(function (f) { if (on) s[f.id] = true; else delete s[f.id]; });
    renderFiles(); clearAnswer();
  }
  $("select-all").addEventListener("click", function () { setAll(true); });
  $("select-none").addEventListener("click", function () { setAll(false); });

  $("lib-toggle").addEventListener("click", function () {
    var open = $("library").classList.toggle("open");
    $("lib-toggle").setAttribute("aria-expanded", String(open));
  });

  // ---------- upload ----------
  $("file-input").addEventListener("change", function (e) {
    var fs = e.target.files;
    $("upload-btn").disabled = !fs.length || !state.subject;
  });
  $("upload-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var input = $("file-input"), files = Array.prototype.slice.call(input.files),
        subject = state.subject, owner = state.account, msg = $("upload-msg");
    if (!subject) { setMsg(msg, "Add a subject first."); return; }
    if (!files.length) { setMsg(msg, "Choose a file first."); return; }
    $("upload-btn").disabled = true;
    input.disabled = true;
    var added = 0, dup = 0, failed = [], i = 0;
    function next() {
      if (i >= files.length) return Promise.resolve();
      var f = files[i++];
      if (f.size > 50 * 1024 * 1024) { failed.push(f.name + ": exceeds 50 MB"); return Promise.resolve().then(next); }
      setMsg(msg, "Saving " + f.name + " (" + i + " of " + files.length + ")…", true);
      return Promise.resolve().then(function () { return lib().add(owner, subject, f); }).then(function (r) {
        if (r && r.added) added++; else dup++;
      }).catch(function (e) { failed.push(f.name + ": " + errText(e)); }).then(next);
    }
    next().finally(function () { input.disabled = false; }).then(function () {
      input.value = ""; $("upload-name").textContent = "PDF or TXT · up to 50 MB per file";
      var parts = [];
      if (added) parts.push(added + " added");
      if (dup) parts.push(dup + " already in the library");
      if (failed.length) parts.push("failed: " + failed.join("; "));
      setMsg(msg, parts.join(". ") + ".", !failed.length);
      if (subject !== state.subject || owner !== state.account) return;
      clearAnswer();
      // Select newly uploaded documents.
      var before = {}; state.files.forEach(function (x) { before[x.id] = true; });
      return Promise.resolve().then(function () { return lib().files(owner, subject); }).then(function (docs) {
        var fresh = (docs || []).map(function (x) { return x.id; }).filter(function (id) { return !before[id]; });
        return loadFiles(fresh);
      }).catch(function () { return loadFiles(); });
    });
  });

  // ---------- ask ----------
  function clearAnswer() {
    state.askSeq++;
    if (state.askCtl) { state.askCtl.abort(); state.askCtl = null; }
    $("answer-box").hidden = true;
    $("answer-box").setAttribute("aria-busy", "false");
    $("answer-text").textContent = ""; $("passages").replaceChildren(); $("passage-empty").hidden = false;
    setMsg($("ask-msg"), "");
    $("ask-btn").disabled = !selectedIds().length || !$("question").value.trim(); $("ask-btn").textContent = "Ask";
  }

  $("ask-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var q = $("question").value.trim(), ids = selectedIds(), subject = state.subject, owner = state.account;
    if (!subject) { setMsg($("ask-msg"), "Add a subject first."); return; }
    if (!ids.length) { setMsg($("ask-msg"), "Select at least one file in the library."); return; }
    if (!q) { setMsg($("ask-msg"), "Type a question."); $("question").focus(); return; }
    clearAnswer();
    var seq = state.askSeq, ctl = new AbortController(); state.askCtl = ctl;
    var box = $("answer-box"); box.hidden = false; box.setAttribute("aria-busy", "true");
    $("answer-text").textContent = "Searching " + ids.length + " file" + (ids.length === 1 ? "" : "s") + "…";
    $("ask-btn").disabled = true; $("ask-btn").textContent = "Asking…";
    Promise.resolve().then(function () { return lib().search(owner, subject, ids, q); }).then(function (hits) {
      if (seq !== state.askSeq || owner !== state.account) throw new DOMException("stale", "AbortError");
      return api("POST", "/api/ask", { question: q, passages: hits || [] }, { signal: ctl.signal });
    }).then(function (r) {
      if (seq !== state.askSeq) return;
      renderAnswer(r);
    }).catch(function (e) {
      if (seq !== state.askSeq) return;
      box.hidden = true; // selections and question are kept
      setMsg($("ask-msg"), errText(e));
    }).then(function () {
      if (seq !== state.askSeq) return;
      box.setAttribute("aria-busy", "false");
      $("ask-btn").disabled = !selectedIds().length || !$("question").value.trim(); $("ask-btn").textContent = "Ask";
      state.askCtl = null;
    });
  });
  $("question").addEventListener("input", clearAnswer);
  $("question").addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); $("ask-form").requestSubmit(); }
  });

  function renderAnswer(r) { drawStudyCards($("answer-text"), r.cards, r.sources); }

  setMode("login");
  if (new URLSearchParams(location.search).get("auth") === "invalid") {
    banner("That email link is invalid or expired. Request a new one.", true);
    history.replaceState(null, "", "/");
  }
  loadSession();
})();
