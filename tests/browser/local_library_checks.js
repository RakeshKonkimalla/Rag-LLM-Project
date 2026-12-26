/* Browser checks for web/static/local-library.js. Served by tests/test_local_library_browser.py
   through the real app, so the real Content-Security-Policy applies. Reports to /__test__/report. */
(function () {
  'use strict';
  var phase = new URLSearchParams(location.search).get('phase') || '1';
  var results = [];
  var L = window.localLibrary;

  function check(name, ok, detail) { results.push({ name: name, ok: !!ok, detail: ok ? '' : String(detail === undefined ? '' : detail) }); }
  function expectReject(name, promise, code) {
    return promise.then(function () { check(name, false, 'resolved'); },
      function (e) { check(name, e && e.code === code && e.message.length > 10, 'code=' + (e && e.code) + ' msg=' + (e && e.message)); });
  }
  function txt(name, body) { return new File([body], name, { type: 'text/plain' }); }

  function pdfBytes(pages) {
    var objs = [], n = 3 + pages.length * 2;
    objs[1] = '<< /Type /Catalog /Pages 2 0 R >>';
    var kids = pages.map(function (_, i) { return (4 + i * 2) + ' 0 R'; }).join(' ');
    objs[2] = '<< /Type /Pages /Kids [' + kids + '] /Count ' + pages.length + ' >>';
    objs[3] = '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>';
    pages.forEach(function (t, i) {
      var c = 'BT /F1 14 Tf 40 700 Td (' + t.replace(/[()\\]/g, '') + ') Tj ET';
      objs[4 + i * 2] = '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents ' + (5 + i * 2) + ' 0 R /Resources << /Font << /F1 3 0 R >> >> >>';
      objs[5 + i * 2] = '<< /Length ' + c.length + ' >>\nstream\n' + c + '\nendstream';
    });
    var out = '%PDF-1.4\n', offs = [];
    for (var i = 1; i < objs.length; i++) { offs[i] = out.length; out += i + ' 0 obj\n' + objs[i] + '\nendobj\n'; }
    var x = out.length;
    out += 'xref\n0 ' + objs.length + '\n0000000000 65535 f \n';
    for (i = 1; i < objs.length; i++) out += ('0000000000' + offs[i]).slice(-10) + ' 00000 n \n';
    out += 'trailer\n<< /Size ' + objs.length + ' /Root 1 0 R >>\nstartxref\n' + x + '\n%%EOF';
    return new TextEncoder().encode(out);
  }
  function pdf(name, pages) { return new File([pdfBytes(pages)], name, { type: 'application/pdf' }); }

  var STOCK = ['C', 'C++', 'C#', 'Python', 'Java', 'Java Script', 'Ruby', 'Frontend-Web development',
    'Backend-Web development', 'Mathematics', 'Physics', 'Chemistry'];
  var A = 'account-aaaa', B = 'account-bbbb';

  function phase1() {
    var ids = {};
    return L.subjects(A).then(function (s) {
      check('stock subjects present and ordered', JSON.stringify(s) === JSON.stringify(STOCK), JSON.stringify(s));
      return L.createSubject(A, '  my   Notes ');
    }).then(function (n) {
      check('createSubject cleans whitespace', n === 'my Notes', n);
      return L.createSubject(A, 'MY NOTES');
    }).then(function (n) {
      check('createSubject case-insensitive returns existing', n === 'my Notes', n);
      return L.createSubject(A, 'physics');
    }).then(function (n) {
      check('stock subject canonical name', n === 'Physics', n);
      return L.subjects(A);
    }).then(function (s) {
      check('custom subject listed after stock', s.length === 13 && s[12] === 'my Notes', JSON.stringify(s));
      return expectReject('blank subject rejected', L.createSubject(A, '   '), 'bad_subject');
    }).then(function () {
      return L.add(A, 'physics', txt('motion.txt', 'Newton second law: force equals mass times acceleration.\n\nVelocity is the rate of change of displacement.'));
    }).then(function (r) {
      check('txt add', r.added === true, JSON.stringify(r));
      return L.add(A, 'Physics', txt('renamed.txt', 'Newton second law: force equals mass times acceleration.\n\nVelocity is the rate of change of displacement.'));
    }).then(function (r) {
      check('duplicate content in same subject not re-added', r.added === false, JSON.stringify(r));
      return L.add(A, 'Chemistry', txt('motion.txt', 'Newton second law: force equals mass times acceleration.\n\nVelocity is the rate of change of displacement.'));
    }).then(function (r) {
      check('same content in other subject is independent', r.added === true, JSON.stringify(r));
      return L.add(A, 'Physics', txt('chem.txt', 'Sodium chloride dissolves in water because of ion dipole interactions.'));
    }).then(function () {
      return L.add(A, 'Physics', pdf('waves.pdf', ['Introduction page about optics and lenses', 'Diffraction gratings separate wavelengths of light using interference']));
    }).then(function (r) {
      check('pdf add', r.added === true, JSON.stringify(r));
      return L.files(A, 'Physics');
    }).then(function (f) {
      check('files lists three with numeric ids', f.length === 3 && f.every(function (x) { return typeof x.id === 'number'; }), JSON.stringify(f));
      check('files names', f.map(function (x) { return x.name; }).join() === 'motion.txt,chem.txt,waves.pdf', JSON.stringify(f));
      f.forEach(function (x) { ids[x.name] = x.id; });
      return L.search(A, 'Physics', [ids['motion.txt'], ids['chem.txt'], ids['waves.pdf']], 'What does force equal?');
    }).then(function (r) {
      check('txt search hit has contract fields', r.length >= 1 && r[0].name === 'motion.txt' && r[0].page === null &&
        r[0].document_id === ids['motion.txt'] && typeof r[0].score === 'number' && /force/i.test(r[0].text), JSON.stringify(r));
      return L.search(A, 'Physics', [ids['motion.txt'], ids['chem.txt'], ids['waves.pdf']], 'diffraction gratings interference');
    }).then(function (r) {
      check('pdf search hit reports page number', r.length >= 1 && r[0].name === 'waves.pdf' && r[0].page === 2, JSON.stringify(r));
      return L.search(A, 'Physics', [ids['chem.txt']], 'force acceleration newton');
    }).then(function (r) {
      check('only checked documents are searched', r.length === 0, JSON.stringify(r));
      return L.search(A, 'Physics', [ids['motion.txt']], 'zzzzqqq unrelated');
    }).then(function (r) {
      check('no relevant passages gives empty', r.length === 0, JSON.stringify(r));
      var long = []; for (var i = 0; i < 40; i++) long.push('Entropy topic number ' + i + ' discusses entropy and heat. ' + 'filler '.repeat(120));
      return L.add(A, 'Mathematics', txt('long.txt', long.join('\n\n'))).then(function () { return L.files(A, 'Mathematics'); });
    }).then(function (f) {
      return L.search(A, 'Mathematics', [f[0].id], 'entropy heat');
    }).then(function (r) {
      check('at most five results, sorted by score', r.length === 5 && r.every(function (x, i) { return i === 0 || r[i - 1].score >= x.score; }), r.length);
      // accounts
      return L.subjects(B);
    }).then(function (s) {
      check('other account sees no custom subjects', s.length === 12, JSON.stringify(s));
      return L.files(B, 'Physics');
    }).then(function (f) {
      check('other account sees no files', f.length === 0, JSON.stringify(f));
      return L.search(B, 'Physics', [ids['motion.txt']], 'force acceleration');
    }).then(function (r) {
      check('other account cannot search by guessed ids', r.length === 0, JSON.stringify(r));
      return L.add(B, 'Physics', txt('motion.txt', 'Newton second law: force equals mass times acceleration.\n\nVelocity is the rate of change of displacement.'));
    }).then(function (r) {
      check('same file added by other account is not a duplicate', r.added === true, JSON.stringify(r));
      return L.files(A, 'Physics');
    }).then(function (f) {
      check('first account unaffected', f.length === 3, JSON.stringify(f));
      // cross-subject id guess
      return L.search(A, 'Chemistry', [ids['motion.txt']], 'force acceleration');
    }).then(function (r) {
      check('ids from another subject are ignored', r.length === 0, JSON.stringify(r));
      return L.search(A, 'No such subject', [1, 2, 3], 'force');
    }).then(function (r) {
      check('unknown subject searches empty', r.length === 0, JSON.stringify(r));
      // errors
      return expectReject('50 MB limit', L.add(A, 'Physics', { name: 'big.pdf', size: 50 * 1024 * 1024 + 1 }), 'too_large');
    }).then(function () {
      return expectReject('empty file', L.add(A, 'Physics', txt('e.txt', '')), 'empty');
    }).then(function () {
      return expectReject('unsupported type', L.add(A, 'Physics', new File(['hello'], 'x.exe')), 'unsupported');
    }).then(function () {
      return expectReject('fake pdf', L.add(A, 'Physics', new File(['not really'], 'x.pdf')), 'pdf_unreadable');
    }).then(function () {
      return expectReject('pdf without text', L.add(A, 'Physics', pdf('blank.pdf', [''])), 'no_text');
    }).then(function () {
      return expectReject('unknown subject on add', L.add(A, 'Nope', txt('a.txt', 'abc def')), 'no_subject');
    }).then(function () {
      return expectReject('missing account', L.subjects(''), 'no_account');
    }).then(function () {
      var origins = performance.getEntriesByType('resource').map(function (e) { return e.name; });
      check('only same-origin resources loaded (no CDN)', origins.every(function (u) { return u.indexOf(location.origin) === 0; }), origins.join());
      check('pdf.js module and worker served locally', origins.some(function (u) { return /vendor\/pdfjs\/pdf\.min\.mjs/.test(u); }), origins.join());
    });
  }

  function phase2() {
    return L.files(A, 'Physics').then(function (f) {
      check('files persist across page reload', f.map(function (x) { return x.name; }).join() === 'motion.txt,chem.txt,waves.pdf', JSON.stringify(f));
      var ids = f.map(function (x) { return x.id; });
      return L.search(A, 'Physics', ids, 'diffraction gratings').then(function (r) {
        check('search works after reload', r.length >= 1 && r[0].name === 'waves.pdf' && r[0].page === 2, JSON.stringify(r));
        return L.add(A, 'Physics', txt('again.txt', 'Newton second law: force equals mass times acceleration.\n\nVelocity is the rate of change of displacement.'));
      });
    }).then(function (r) {
      check('dedup persists across reload', r.added === false, JSON.stringify(r));
      return L.subjects(A);
    }).then(function (s) {
      check('custom subject persists', s.indexOf('my Notes') === 12, JSON.stringify(s));
      return L.files(B, 'Physics');
    }).then(function (f) {
      check('account B data persists separately', f.length === 1, JSON.stringify(f));
    });
  }

  function report(error) {
    var body = JSON.stringify({ phase: phase, results: results, error: error ? String(error && error.stack || error) : null });
    return fetch('/__test__/report', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: body });
  }

  if (!L) { check('window.localLibrary defined', false, 'missing'); report(); return; }
  (phase === '2' ? phase2() : phase1()).then(function () { return report(); }, report);
})();
