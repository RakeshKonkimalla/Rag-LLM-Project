// Shared by the authenticated workspace and the read-only sample shelf.
(function () {
  const el = id => document.getElementById(id);
  window.createShelf = function (onToggle) {
    let docs = [], selection = {}, page = 0;
    const size = 6;
    function draw() {
      const term = el('shelf-search').value.trim().toLowerCase();
      const matches = docs.filter(d => d.name.toLowerCase().includes(term));
      const pages = Math.max(1, Math.ceil(matches.length / size));
      page = Math.min(page, pages - 1);
      const list = el('file-list'); list.replaceChildren();
      matches.slice(page * size, (page + 1) * size).forEach(d => {
        const li = document.createElement('li'), label = document.createElement('label'), input = document.createElement('input'), tag = document.createElement('small'), title = document.createElement('strong');
        input.type = 'checkbox'; input.value = d.id; input.checked = !!selection[d.id]; input.setAttribute('aria-label', d.name);
        input.addEventListener('change', () => onToggle(d.id, input.checked));
        tag.textContent = d.name.toLowerCase().endsWith('.pdf') ? 'PDF' : 'TXT'; title.textContent = d.name;
        li.className = 'jacket tone-' + (d.id % 4); label.append(tag, input, title); li.append(label); list.append(li);
      });
      el('shelf-prev').disabled = page === 0; el('shelf-next').disabled = page >= pages - 1;
      el('shelf-range').textContent = matches.length ? `${page * size + 1}–${Math.min((page + 1) * size, matches.length)} of ${matches.length}` : '0 files';
      el('files-empty').hidden = matches.length > 0;
      el('files-empty').textContent = docs.length ? 'No matching files. Try a shorter filename.' : 'Add your first set of notes for this subject.';
    }
    el('shelf-search').oninput = () => { page = 0; draw(); };
    el('shelf-prev').onclick = () => { page--; draw(); }; el('shelf-next').onclick = () => { page++; draw(); };
    return {render(files, selected) {docs = files; selection = selected; draw();}, reset(){page=0; el('shelf-search').value='';}};
  };
  window.drawStudyCards = function (out, cards, sources) {
    out.replaceChildren();
    const passages = el('passages'); passages.replaceChildren();
    const refs = new Map();
    el('passage-empty').hidden = !cards.length ? false : cards.some(c => c.source_ids.length);
    if (!cards.length) {out.textContent = 'The selected notes don’t answer this question. Try another file or ask about a specific term.'; return;}
    cards.forEach(card => {
      const box = document.createElement('section'), title = document.createElement('h3'), text = document.createElement('p');
      box.className = 'answer-card'; title.textContent = card.title; text.textContent = card.text; box.append(title,text);
      card.source_ids.forEach(id => {const src = sources[id-1]; if (!src) return;
        if (!refs.has(id)) {
          const details = document.createElement('details'), label = document.createElement('summary'), quote = document.createElement('blockquote'), meta=document.createElement('small');
          label.textContent = `[${id}] ${src.name}`; meta.textContent = src.page ? 'p. ' + src.page : 'TXT'; label.append(meta); quote.textContent = src.text;
          details.id='passage-'+id; details.append(label,quote); passages.append(details); refs.set(id,details);
        }
        const link = document.createElement('button'); link.type='button'; link.className='ref-chip'; link.textContent=`[${id}]`; link.setAttribute('aria-label',`Read passage ${id}: ${src.name}`); link.setAttribute('aria-controls','passage-'+id);
        link.onclick=()=>{const details=refs.get(id);details.open=true;details.querySelector('summary').focus();details.scrollIntoView({block:'nearest'});};
        box.append(link);
      }); out.append(box);
    });
  };
})();
