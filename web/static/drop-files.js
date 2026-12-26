// Dropping files stages the same native input as the picker; saving is explicit.
(() => {
  const zone = document.getElementById('upload-form');
  const input = document.getElementById('file-input');
  const status = document.getElementById('upload-msg');
  const filenames = document.getElementById('upload-name');
  const hint = filenames.textContent;
  input.addEventListener('change', () => {
    filenames.textContent = input.files.length ? Array.from(input.files, f => f.name).join('\n') : hint;
  });
  const hasFiles = e => Array.from(e.dataTransfer?.types || []).includes('Files');
  const reset = () => zone.classList.remove('drag-active');
  for (const name of ['dragover', 'drop']) document.addEventListener(name, e => {
    if (hasFiles(e)) e.preventDefault(); // never navigate away with the dropped file
    if (name === 'drop') reset();
  });
  zone.addEventListener('dragover', e => {
    if (!hasFiles(e)) return;
    e.preventDefault(); e.dataTransfer.dropEffect = input.disabled ? 'none' : 'copy';
    if (!input.disabled) zone.classList.add('drag-active');
  });
  zone.addEventListener('dragleave', e => { if (!zone.contains(e.relatedTarget)) reset(); });
  zone.addEventListener('drop', e => {
    if (!hasFiles(e) || input.disabled) return;
    e.preventDefault(); reset();
    const files = Array.from(e.dataTransfer.files);
    if (!files.length || files.some(f => !/\.(pdf|txt)$/i.test(f.name) || f.size > 50*1024*1024)) {
      status.textContent = 'Choose PDF or TXT files up to 50 MB each. This drop was not added.';
      status.classList.remove('ok'); return;
    }
    input.files = e.dataTransfer.files;
    input.dispatchEvent(new Event('change', {bubbles:true}));
    status.textContent = '';
  });
})();
