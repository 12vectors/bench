/* Organization branding in the header (task 211).

   The server writes the brand slot — logo images under /brand/<revision>/
   and the organization's name, hidden while a logo is there. A logo that
   fails to load (removed, refused, a network hiccup) must not leave the
   header blank, so the first failure hides every logo image and shows the
   name instead: the readable fallback. Nothing else is done here, and an
   unbranded page has no .branded slot, so this changes nothing on it. */

function showName(slot) {
  for (const img of slot.querySelectorAll('img.logo')) img.classList.add('broken');
  const name = slot.querySelector('.logo-name');
  if (name) name.hidden = false;
}

function wireBrand(root = document) {
  const slot = root.querySelector('.brand.branded');
  if (!slot) return false;
  for (const img of slot.querySelectorAll('img.logo')) {
    // an image that already failed before this module ran
    if (img.complete && img.naturalWidth === 0 && img.getAttribute('src')) {
      showName(slot);
      return true;
    }
    img.addEventListener('error', () => showName(slot), { once: true });
  }
  return true;
}

export {
  wireBrand
};
