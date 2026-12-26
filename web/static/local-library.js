/*
 * Notant local library: browser-only storage and search.
 *
 * Originals never leave the browser. Text is extracted here (PDF.js bundled
 * under /static/vendor/pdfjs/, no CDN) and only searchable passages are kept
 * in IndexedDB, one database per verified account id.
 *
 * window.localLibrary = {
 *   subjects(owner)                      -> Promise<string[]>   stock subjects, then the account's own
 *   createSubject(owner, name)           -> Promise<string>     canonical name
 *   files(owner, subject)                -> Promise<{id, name}[]>
 *   add(owner, subject, file)            -> Promise<{added: boolean}>
 *   search(owner, subject, ids, question)-> Promise<{name, page, text, document_id, score}[]>
 * }
 * Errors are Error objects with a user-readable message and a `code`.
 */
(function () {
  'use strict';

  // Keep identical to BASELINE_SUBJECTS in library_store.py.
  var BASELINE_SUBJECTS = ['C', 'C++', 'C#', 'Python', 'Java', 'Java Script', 'Ruby',
    'Frontend-Web development', 'Backend-Web development', 'Mathematics', 'Physics', 'Chemistry'];
  var MAX_BYTES = 50 * 1024 * 1024;
  var MAX_SUBJECT_LEN = 60;
  var MAX_RESULTS = 5;
  var CHUNK_CHARS = 900;
  var CHUNK_OVERLAP = 150;
  var DB_PREFIX = 'notant-local-library:';
  var DB_VERSION = 1;
  var EXTENSIONS = ['pdf', 'txt', 'md'];

  // Directory of this script, so vendored PDF.js resolves wherever /static is mounted.
  var SCRIPT_SRC = (document.currentScript && document.currentScript.src) || '';
  var BASE = SCRIPT_SRC ? SCRIPT_SRC.replace(/[^\/]*(\?.*)?$/, '') : '/static/';
  var PDFJS_URL = BASE + 'vendor/pdfjs/pdf.min.mjs';
  var PDFJS_WORKER_URL = BASE + 'vendor/pdfjs/pdf.worker.min.mjs';

  function fail(code, message, cause) {
    var e = new Error(message);
    e.code = code;
    if (cause) e.cause = cause;
    return e;
  }

  // ---------- inputs ----------

  function cleanOwner(owner) {
    if (typeof owner !== 'string' || !owner.trim()) {
      throw fail('no_account', 'Sign in to use your library.');
    }
    return owner.trim();
  }

  function cleanSubject(name) {
    if (typeof name !== 'string') throw fail('bad_subject', 'Subject name must be text.');
    name = name.replace(/\s+/g, ' ').trim();
    if (!name) throw fail('bad_subject', 'Enter a subject name.');
    if (name.length > MAX_SUBJECT_LEN) {
      throw fail('bad_subject', 'Subject names can be at most ' + MAX_SUBJECT_LEN + ' characters.');
    }
    if (/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/.test(name)) {
      throw fail('bad_subject', 'Subject name has invalid characters.');
    }
    return name;
  }

  function subjectKey(name) {
    return name.replace(/\s+/g, ' ').trim().toLowerCase();
  }

  function baselineFor(name) {
    var key = subjectKey(name);
    for (var i = 0; i < BASELINE_SUBJECTS.length; i++) {
      if (subjectKey(BASELINE_SUBJECTS[i]) === key) return { key: key, name: BASELINE_SUBJECTS[i] };
    }
    return null;
  }

  // ---------- IndexedDB plumbing ----------

  var connections = {}; // owner -> Promise<IDBDatabase>

  function reqP(request) {
    return new Promise(function (resolve, reject) {
      request.onsuccess = function () { resolve(request.result); };
      request.onerror = function () { reject(request.error); };
    });
  }

  function txDone(tx) {
    return new Promise(function (resolve, reject) {
      tx.oncomplete = function () { resolve(); };
      tx.onerror = function () { reject(tx.error); };
      tx.onabort = function () { reject(tx.error || fail('aborted', 'The save was cancelled.')); };
    });
  }

  function friendly(err, fallback) {
    if (err && err.code && typeof err.code === 'string') return err;
    var name = err && err.name;
    if (name === 'QuotaExceededError' || (err && err.code === 22)) {
      return fail('quota', 'Your browser is out of storage space. Delete some files or free up disk space, then try again.', err);
    }
    if (name === 'InvalidStateError' || name === 'SecurityError' || name === 'UnknownError') {
      return fail('storage_unavailable', 'Your browser is blocking local storage (private mode or storage disabled?). Allow site data for this page and reload.', err);
    }
    if (name === 'VersionError') {
      return fail('storage_version', 'Your saved library was made by a newer version. Reload the page and try again.', err);
    }
    return fail('storage', (fallback || 'Something went wrong with local storage.') + ' Reload and try again.', err);
  }

  function openDb(owner) {
    if (connections[owner]) return connections[owner];
    var p = new Promise(function (resolve, reject) {
      if (!window.indexedDB) {
        reject(fail('storage_unavailable', 'This browser does not support local storage for your library. Try a current version of Chrome, Edge, Firefox or Safari.'));
        return;
      }
      var req;
      try { req = indexedDB.open(DB_PREFIX + owner, DB_VERSION); } catch (e) { reject(friendly(e)); return; }
      req.onupgradeneeded = function () {
        var db = req.result;
        db.createObjectStore('subjects', { keyPath: 'key' });
        var docs = db.createObjectStore('documents', { keyPath: 'id', autoIncrement: true });
        docs.createIndex('subject', 'subjectKey');
        docs.createIndex('subject_hash', ['subjectKey', 'hash'], { unique: true });
        var chunks = db.createObjectStore('chunks', { keyPath: 'id', autoIncrement: true });
        chunks.createIndex('doc', 'docId');
      };
      req.onblocked = function () {
        reject(fail('storage_blocked', 'Close other Notant tabs, then try again.'));
      };
      req.onerror = function () { reject(friendly(req.error)); };
      req.onsuccess = function () {
        var db = req.result;
        // Another tab upgrading or the browser closing storage: drop the cached handle, reopen next call.
        db.onversionchange = function () { db.close(); delete connections[owner]; };
        db.onclose = function () { delete connections[owner]; };
        resolve(db);
      };
    });
    connections[owner] = p;
    p.catch(function () { if (connections[owner] === p) delete connections[owner]; });
    return p;
  }

  // Run fn(tx) in a transaction; retry once if the cached connection was closed underneath us.
  function withTx(owner, stores, mode, fn) {
    function attempt(retry) {
      return openDb(owner).then(function (db) {
        var tx;
        try { tx = db.transaction(stores, mode); } catch (e) {
          if (retry && e && e.name === 'InvalidStateError') { delete connections[owner]; return attempt(false); }
          throw e;
        }
        var done = txDone(tx);
        var out;
        try { out = Promise.resolve(fn(tx)); } catch (e) { try { tx.abort(); } catch (_) {} out = Promise.reject(e); }
        out.catch(function () { try { tx.abort(); } catch (_) {} });
        return Promise.all([out, done.catch(function (e) { return out.then(function () { throw e; }); })])
          .then(function (r) { return r[0]; });
      });
    }
    return attempt(true).catch(function (e) { throw friendly(e); });
  }

  // Existing subject for this account (stock or custom) -> {key, name} or undefined.
  function resolveSubject(tx, name) {
    var clean;
    try { clean = cleanSubject(name); } catch (e) { return Promise.resolve(undefined); }
    var base = baselineFor(clean);
    if (base) return Promise.resolve(base);
    return reqP(tx.objectStore('subjects').get(subjectKey(clean)));
  }

  // ---------- text processing ----------

  var STOP = {};
  ('a an and are as at be been but by can could did do does for from had has have how i if in into is it its me my of on or our so ' +
   'than that the their them then there these they this to us was we were what when where which who why will with would you your about tell explain')
    .split(' ').forEach(function (w) { STOP[w] = 1; });

  function stem(w) {
    if (w.length > 5 && /ing$/.test(w)) return w.slice(0, -3);
    if (w.length > 4 && /ies$/.test(w)) return w.slice(0, -3) + 'y';
    if (w.length > 4 && /ed$/.test(w)) return w.slice(0, -2);
    if (w.length > 3 && /s$/.test(w) && !/ss$/.test(w)) return w.slice(0, -1);
    return w;
  }

  function tokenize(text, dropStop) {
    var words = (text || '').toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
    var out = [];
    for (var i = 0; i < words.length; i++) {
      var w = words[i];
      if (dropStop && (STOP[w] || (w.length < 2 && !/\d/.test(w)))) continue;
      out.push(stem(w));
    }
    return out;
  }

  function chunkText(text) {
    text = text.replace(/\r\n?/g, '\n').replace(/[ \t\f\v]+/g, ' ').replace(/\n{3,}/g, '\n\n').trim();
    var out = [];
    var i = 0;
    while (i < text.length) {
      var end = Math.min(text.length, i + CHUNK_CHARS);
      if (end < text.length) {
        // prefer paragraph, then sentence, then word boundary in the back half of the window
        var win = text.slice(i, end);
        var floor = Math.floor(CHUNK_CHARS / 2);
        var cut = Math.max(win.lastIndexOf('\n\n'), win.lastIndexOf('. '), win.lastIndexOf('\n'));
        if (cut < floor) cut = win.lastIndexOf(' ');
        if (cut >= floor) end = i + cut + 1;
      }
      var piece = text.slice(i, end).trim();
      if (piece) out.push(piece);
      if (end >= text.length) break;
      i = Math.max(end - CHUNK_OVERLAP, i + 1);
      var sp = text.indexOf(' ', i); // start the overlap on a word boundary
      if (sp !== -1 && sp < end) i = sp + 1;
    }
    return out;
  }

  // ---------- files ----------

  function extOf(name) {
    var m = /\.([A-Za-z0-9]+)$/.exec(name || '');
    return m ? m[1].toLowerCase() : '';
  }

  function readBytes(file) {
    if (file.arrayBuffer) return file.arrayBuffer();
    return new Promise(function (resolve, reject) {
      var r = new FileReader();
      r.onload = function () { resolve(r.result); };
      r.onerror = function () { reject(r.error); };
      r.readAsArrayBuffer(file);
    });
  }

  function hex(buf) {
    var a = new Uint8Array(buf), s = '';
    for (var i = 0; i < a.length; i++) s += (a[i] < 16 ? '0' : '') + a[i].toString(16);
    return s;
  }

  function sha256(data) {
    if (!window.crypto || !crypto.subtle) {
      return Promise.reject(fail('insecure_context', 'Your library needs a secure (https) page. Open Notant over https.'));
    }
    return crypto.subtle.digest('SHA-256', data).then(hex);
  }

  // Hash scoped to account + subject: identical files in another subject or account are independent,
  // and the stored value cannot be matched against a bare file hash.
  function scopedHash(owner, key, bytes) {
    return sha256(bytes).then(function (h) {
      return sha256(new TextEncoder().encode(owner + '\u0000' + key + '\u0000' + h));
    });
  }

  var pdfjsPromise = null;
  function loadPdfjs() {
    if (!pdfjsPromise) {
      // Dynamic import works from a classic script and is allowed by script-src 'self'.
      pdfjsPromise = import(PDFJS_URL).then(function (lib) {
        lib.GlobalWorkerOptions.workerSrc = PDFJS_WORKER_URL;
        return lib;
      }).catch(function (e) {
        pdfjsPromise = null;
        throw fail('pdf_engine', 'The PDF reader could not load. Reload the page and try again.', e);
      });
    }
    return pdfjsPromise;
  }

  function extractPdf(bytes) {
    return loadPdfjs().then(function (pdfjs) {
      var task = pdfjs.getDocument({
        data: new Uint8Array(bytes),
        isEvalSupported: false,
        useWorkerFetch: false,
        disableFontFace: true
      });
      return task.promise.then(function (pdf) {
        var pages = [];
        function next(n) {
          if (n > pdf.numPages) return Promise.resolve();
          return pdf.getPage(n).then(function (page) {
            return page.getTextContent().then(function (tc) {
              var s = '';
              for (var i = 0; i < tc.items.length; i++) {
                s += tc.items[i].str;
                s += tc.items[i].hasEOL ? '\n' : ' ';
              }
              pages.push({ page: n, text: s });
              page.cleanup();
            });
          }).then(function () { return next(n + 1); });
        }
        return next(1).then(function () { pdf.destroy(); return pages; },
          function (e) { pdf.destroy(); throw e; });
      });
    }).catch(function (e) {
      if (e && typeof e.code === 'string') throw e;
      if (e && e.name === 'PasswordException') {
        throw fail('pdf_encrypted', 'This PDF is password protected. Remove the password and add it again.', e);
      }
      throw fail('pdf_unreadable', 'This PDF could not be read. It may be damaged; try re-exporting it.', e);
    });
  }

  function extractText(bytes, name) {
    var text = new TextDecoder('utf-8', { fatal: false }).decode(bytes);
    if (/\u0000/.test(text.slice(0, 4096))) {
      throw fail('unsupported', '"' + name + '" does not look like a text file.');
    }
    return [{ page: null, text: text }];
  }

  function extract(file, bytes) {
    var isPdf = String.fromCharCode.apply(null, new Uint8Array(bytes.slice(0, 5))) === '%PDF-';
    var ext = extOf(file.name);
    if (isPdf) return extractPdf(bytes);
    if (ext === 'pdf') {
      return Promise.reject(fail('pdf_unreadable', '"' + file.name + '" is not a valid PDF.'));
    }
    if (EXTENSIONS.indexOf(ext) === -1) {
      return Promise.reject(fail('unsupported', 'Only PDF and TXT files are supported.'));
    }
    return Promise.resolve().then(function () { return extractText(bytes, file.name); });
  }

  // ---------- public API ----------

  function subjects(owner) {
    return Promise.resolve().then(function () {
      owner = cleanOwner(owner);
      return withTx(owner, ['subjects'], 'readonly', function (tx) {
        return reqP(tx.objectStore('subjects').getAll());
      });
    }).then(function (rows) {
      var custom = rows.map(function (r) { return r.name; })
        .sort(function (a, b) { return a.localeCompare(b, undefined, { sensitivity: 'base' }) || (a < b ? -1 : 1); });
      return BASELINE_SUBJECTS.concat(custom);
    });
  }

  function createSubject(owner, name) {
    return Promise.resolve().then(function () {
      owner = cleanOwner(owner);
      name = cleanSubject(name);
      var base = baselineFor(name);
      if (base) return base.name;
      var key = subjectKey(name);
      return withTx(owner, ['subjects'], 'readwrite', function (tx) {
        var store = tx.objectStore('subjects');
        return reqP(store.get(key)).then(function (existing) {
          if (existing) return existing.name;
          store.put({ key: key, name: name, created: Date.now() });
          return name;
        });
      });
    });
  }

  function files(owner, subject) {
    return Promise.resolve().then(function () {
      owner = cleanOwner(owner);
      return withTx(owner, ['subjects', 'documents'], 'readonly', function (tx) {
        return resolveSubject(tx, subject).then(function (s) {
          if (!s) return [];
          return reqP(tx.objectStore('documents').index('subject').getAll(s.key));
        });
      });
    }).then(function (docs) {
      return docs.sort(function (a, b) { return a.id - b.id; })
        .map(function (d) { return { id: d.id, name: d.name }; });
    });
  }

  function add(owner, subject, file) {
    return Promise.resolve().then(function () {
      owner = cleanOwner(owner);
      if (!file || typeof file.name !== 'string' || typeof file.size !== 'number') {
        throw fail('no_file', 'Choose a file to add.');
      }
      if (file.size === 0) throw fail('empty', '"' + file.name + '" is empty.');
      if (file.size > MAX_BYTES) {
        throw fail('too_large', '"' + file.name + '" is ' + (file.size / 1048576).toFixed(1) + ' MB. The limit is 50 MB; split or compress it and try again.');
      }
      var key, bytes;
      var name = file.name.replace(/[\u0000-\u001f\u007f]/g, '').trim().slice(0, 255) || 'Untitled';
      return withTx(owner, ['subjects'], 'readonly', function (tx) {
        return resolveSubject(tx, subject);
      }).then(function (s) {
        if (!s) throw fail('no_subject', 'Pick or create a subject before adding files.');
        key = s.key;
        return readBytes(file);
      }).then(function (b) {
        bytes = b;
        if (bytes.byteLength > MAX_BYTES) throw fail('too_large', 'The limit is 50 MB.');
        return scopedHash(owner, key, bytes);
      }).then(function (hash) {
        // Cheap duplicate check before spending time on extraction.
        return withTx(owner, ['documents'], 'readonly', function (tx) {
          return reqP(tx.objectStore('documents').index('subject_hash').getKey([key, hash]));
        }).then(function (dupe) {
          if (dupe !== undefined) return { added: false };
          return extract(file, bytes).then(function (pages) {
            var passages = [];
            pages.forEach(function (p) {
              chunkText(p.text).forEach(function (t) { passages.push({ page: p.page, text: t }); });
            });
            if (!passages.length) {
              throw fail('no_text', '"' + name + '" has no selectable text. Scanned PDFs and images are not supported yet; use a text-based PDF or TXT file.');
            }
            return save(owner, key, hash, name, file.size, pages.length, passages);
          });
        });
      });
    });
  }

  function save(owner, key, hash, name, size, pageCount, passages) {
    // One transaction: the document and every passage commit together or not at all,
    // so a refresh or crash mid-save never leaves a half-indexed file.
    return withTx(owner, ['documents', 'chunks'], 'readwrite', function (tx) {
      var docs = tx.objectStore('documents');
      return reqP(docs.index('subject_hash').getKey([key, hash])).then(function (dupe) {
        if (dupe !== undefined) return { added: false };
        return reqP(docs.add({
          subjectKey: key, name: name, hash: hash, size: size, pages: pageCount, added: Date.now()
        })).then(function (id) {
          var chunks = tx.objectStore('chunks');
          for (var i = 0; i < passages.length; i++) {
            chunks.add({
              docId: id, subjectKey: key, seq: i, page: passages[i].page, text: passages[i].text,
              terms: tokenize(passages[i].text, true)
            });
          }
          return { added: true };
        });
      });
    });
  }

  function search(owner, subject, ids, question) {
    return Promise.resolve().then(function () {
      owner = cleanOwner(owner);
      var wanted = [];
      (Array.isArray(ids) ? ids : []).forEach(function (v) {
        var n = Number(v);
        if (Number.isInteger(n) && n > 0 && wanted.indexOf(n) === -1) wanted.push(n);
      });
      var qTerms = tokenize(String(question || ''), true);
      if (!wanted.length || !qTerms.length) return [];
      return withTx(owner, ['subjects', 'documents', 'chunks'], 'readonly', function (tx) {
        return resolveSubject(tx, subject).then(function (s) {
          if (!s) return { docs: [], chunks: [] };
          var docStore = tx.objectStore('documents');
          return Promise.all(wanted.map(function (id) { return reqP(docStore.get(id)); })).then(function (docs) {
            // Private by construction: only this account's documents in this subject count.
            docs = docs.filter(function (d) { return d && d.subjectKey === s.key; });
            var idx = tx.objectStore('chunks').index('doc');
            return Promise.all(docs.map(function (d) { return reqP(idx.getAll(d.id)); })).then(function (lists) {
              return { docs: docs, chunks: [].concat.apply([], lists) };
            });
          });
        });
      }).then(function (data) { return rank(data.docs, data.chunks, qTerms); });
    });
  }

  function rank(docs, chunks, qTerms) {
    var names = {};
    docs.forEach(function (d) { names[d.id] = d.name; });
    var N = chunks.length;
    if (!N) return [];
    var uniq = qTerms.filter(function (t, i) { return qTerms.indexOf(t) === i; });
    var df = {}, total = 0;
    chunks.forEach(function (c) {
      var seen = {};
      total += c.terms.length;
      c.terms.forEach(function (t) { seen[t] = 1; });
      Object.keys(seen).forEach(function (t) { df[t] = (df[t] || 0) + 1; });
    });
    var avg = total / N || 1;
    var k1 = 1.5, b = 0.75;
    var scored = [];
    chunks.forEach(function (c) {
      var tf = {};
      c.terms.forEach(function (t) { tf[t] = (tf[t] || 0) + 1; });
      var score = 0, matched = 0;
      uniq.forEach(function (t) {
        var f = tf[t];
        if (!f) return;
        matched++;
        var idf = Math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5));
        score += idf * (f * (k1 + 1)) / (f + k1 * (1 - b + b * c.terms.length / avg));
      });
      if (!matched) return;
      score *= 0.5 + 0.5 * (matched / uniq.length); // reward covering more of the question
      scored.push({
        name: names[c.docId], page: c.page == null ? null : c.page, text: c.text,
        document_id: c.docId, score: Math.round(score * 10000) / 10000, _seq: c.seq
      });
    });
    scored.sort(function (a, b) {
      return b.score - a.score || a.document_id - b.document_id || a._seq - b._seq;
    });
    return scored.slice(0, MAX_RESULTS).map(function (r) { delete r._seq; return r; });
  }

  window.localLibrary = Object.freeze({
    subjects: subjects,
    createSubject: createSubject,
    files: files,
    add: add,
    search: search
  });
})();
