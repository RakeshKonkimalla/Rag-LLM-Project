// Announce outcomes without moving focus or changing the page layout.
function showNotice(id, message, warning = false) {
  const notice = document.getElementById(id);
  clearTimeout(notice.dismissTimer);
  notice.classList.toggle('warning', warning);
  notice.textContent = message;
  notice.dismissTimer = setTimeout(() => { notice.textContent = ''; }, warning ? 12000 : 6000);
}
