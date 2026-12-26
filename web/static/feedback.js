(() => {
  const get = id => document.getElementById(id);
  const dialog = get('feedback-dialog'), form = get('feedback-form'), status = get('feedback-status');
  get('copyright-year').textContent = new Date().getFullYear();
  get('open-feedback').onclick = () => {
    get('feedback-confirmation').textContent = '';
    const signedOut = get('account').hidden;
    status.textContent = signedOut ? 'Sign in to send feedback.' : '';
    get('send-feedback').disabled = signedOut;
    dialog.showModal();
    if (!signedOut) get('feedback-message').focus();
  };
  get('close-feedback').onclick = () => dialog.close();
  let sending = false;
  dialog.addEventListener('cancel', e => { if (sending) e.preventDefault(); });
  form.onsubmit = async event => {
    event.preventDefault();
    if (sending || get('send-feedback').disabled) return;
    const submit = get('send-feedback'), message = get('feedback-message').value.trim();
    if (!message) {status.textContent = 'Write a note before sending.';return;}
    sending = true; submit.disabled = true; submit.textContent = 'Sending…';
    for (const id of ['close-feedback','feedback-kind','feedback-message']) get(id).disabled = true;
    try {
      const session = await (await fetch('/api/session', {cache:'no-store'})).json();
      if (!session.account_id) throw Error('Sign in to send feedback.');
      const response = await fetch('/api/feedback', {method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf}, body:JSON.stringify({kind:get('feedback-kind').value,message})});
      const result = await response.json();
      if (!response.ok) throw Error(typeof result.detail === 'string' ? result.detail : 'Could not send your note. Please try again.');
      form.reset(); status.textContent = ''; dialog.close();
      showNotice('feedback-confirmation', result.message);
    } catch (err) {status.textContent = err.message || 'Could not send feedback. Please try again.';}
    finally {
      sending = false; submit.disabled = false; submit.textContent = 'Send to Notant';
      for (const id of ['close-feedback','feedback-kind','feedback-message']) get(id).disabled = false;
      if (dialog.open) submit.focus();
    }
  };
})();
