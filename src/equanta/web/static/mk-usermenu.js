// Equanta, the account menu in the signed-in bar. Without this script the avatar is a plain link to
// Settings and the menu stays hidden. With it the avatar becomes a menu button: Enter, Space or a click
// opens it, the arrow keys move through it, Escape or a click outside closes it.

const root = document.querySelector('[data-usermenu-root]');
const button = root && root.querySelector('[data-usermenu]');
const pop = root && root.querySelector('.usermenu__pop');

if (button && pop) {
  const items = () => [...pop.querySelectorAll('[role="menuitem"]')];
  const isOpen = () => !pop.hidden;

  const open = (focusItem) => {
    pop.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    if (focusItem) { const first = items()[0]; if (first) first.focus(); }
  };
  const close = (returnFocus) => {
    pop.hidden = true;
    button.setAttribute('aria-expanded', 'false');
    if (returnFocus) button.focus();
  };

  button.setAttribute('role', 'button');
  button.setAttribute('aria-haspopup', 'menu');
  button.addEventListener('click', (ev) => {
    ev.preventDefault();
    if (isOpen()) close(false); else open(false);
  });
  button.addEventListener('keydown', (ev) => {
    if (ev.key === ' ' || ev.key === 'ArrowDown') { ev.preventDefault(); open(true); }
    else if (ev.key === 'Escape' && isOpen()) { ev.preventDefault(); close(true); }
  });

  pop.addEventListener('keydown', (ev) => {
    const list = items();
    const at = list.indexOf(document.activeElement);
    if (ev.key === 'Escape') { ev.preventDefault(); close(true); }
    else if (ev.key === 'ArrowDown') { ev.preventDefault(); list[(at + 1) % list.length].focus(); }
    else if (ev.key === 'ArrowUp') { ev.preventDefault(); list[(at - 1 + list.length) % list.length].focus(); }
    else if (ev.key === 'Home') { ev.preventDefault(); list[0].focus(); }
    else if (ev.key === 'End') { ev.preventDefault(); list[list.length - 1].focus(); }
    else if (ev.key === 'Tab') close(false);
  });

  // a press anywhere outside closes it; so does focus moving away from the menu
  document.addEventListener('pointerdown', (ev) => { if (isOpen() && !root.contains(ev.target)) close(false); });
  root.addEventListener('focusout', (ev) => {
    if (isOpen() && ev.relatedTarget && !root.contains(ev.relatedTarget)) close(false);
  });
}
