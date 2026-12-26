(() => {
  const main = document.querySelector('.feedback-inbox');
  let busy = false;
  // Refresh just the inbox contents. Keep the surrounding document and scroll position.
  async function refresh(url, selector) {
    const response = await fetch(url, {cache:'no-store'});
    if (!response.ok) throw Error('Could not load the inbox. Please try again.');
    const next = new DOMParser().parseFromString(await response.text(), 'text/html').querySelector('.feedback-inbox');
    if (!next) throw Error('Please sign in again.');
    main.replaceChildren(...next.childNodes);
    (main.querySelector(selector) || main.querySelector('nav [aria-current=true]'))?.focus({preventScroll:true});
  }
  document.addEventListener('click', async event => {
    const button = event.target.closest('button[data-item]');
    const link = event.target.closest('.feedback-inbox a[href^="?"]');
    if (!button && !link) return;
    if (link && (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)) return;
    event.preventDefault(); if (busy) return;
    busy = true; main.setAttribute('aria-busy','true');
    // Do not offer review actions on the old list while a filter is loading.
    main.querySelectorAll('button[data-item]').forEach(b => { b.disabled = true; });
    const original = button?.textContent;
    let saved = false;
    try {
      if (link) {
        await refresh(link.href, 'nav [aria-current=true]');
        if (location.href !== link.href) history.pushState(null,'',link.href);
      } else {
        button.disabled = true; button.textContent = 'Saving…';
        const session = await (await fetch('/api/session', {cache:'no-store'})).json();
        const reviewed = button.dataset.reviewed === '0';
        const response = await fetch(`/admin/feedback/${button.dataset.item}/review`, {
          method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf}, body:JSON.stringify({reviewed})
        });
        if (!response.ok) throw Error('Could not update this submission. Please try again.');
        saved = true;
        await refresh(location.href, `button[data-item="${button.dataset.item}"]`);
        showNotice('review-status', reviewed ? 'Marked reviewed.' : 'Submission reopened.');
      }
    } catch (err) {
      showNotice('review-status', saved ? 'Saved. Refresh this page to see the latest inbox.' : err.message, true);
      if (button) {button.disabled = false; button.textContent = original; button.focus();}
    } finally {
      busy = false; main.removeAttribute('aria-busy');
      main.querySelectorAll('button[data-item]').forEach(b => { b.disabled = false; });
    }
  });
  window.addEventListener('popstate', () => location.reload());
})();
