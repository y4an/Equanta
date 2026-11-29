// Equanta, privacy page: the "Don't count my visits" button.
// It sets or clears the va-disable flag in this browser's localStorage, which the analytics
// stub on the public pages checks before it sends anything. Without JavaScript the page says
// the opt-out needs it, and the button stays hidden.

const KEY = 'va-disable';
const BLOCKED = 'This browser blocks the storage the opt-out needs, so it cannot be set here.';
const state = document.getElementById('optout-state');
const button = document.getElementById('optout-button');

// true or false for the flag, or null when storage is blocked
const read = () => {
  try { return Boolean(localStorage.getItem(KEY)); } catch (_) { return null; }
};
const write = (off) => {
  try {
    if (off) localStorage.setItem(KEY, '1'); else localStorage.removeItem(KEY);
    return true;
  } catch (_) { return false; }
};

const show = () => {
  const off = read();
  if (off === null) {
    state.textContent = BLOCKED;
    button.hidden = true;
    return;
  }
  state.textContent = off ? 'Your visits are not counted on this browser.' : 'Your visits are counted on this browser.';
  button.textContent = off ? 'Count my visits again' : "Don't count my visits";
  button.hidden = false;
};

if (state && button) {
  button.addEventListener('click', () => {
    if (write(!read())) show();
    else state.textContent = BLOCKED;
  });
  show();
}
