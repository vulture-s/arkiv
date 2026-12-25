// What the first screen's download buttons need to know. Tested in site/tests/release.test.mjs.

export const LATEST = 'https://github.com/vulture-s/arkiv/releases/latest';
export const API = 'https://api.github.com/repos/vulture-s/arkiv/releases/latest';
const FILES = 'https://github.com/vulture-s/arkiv/releases/download/';

// The endings release.yml uploads. The .msi is for IT departments and stays on the release page.
export const ENDINGS = { mac: '.dmg', win: '-setup.exe' };

// 'phone' = can't install arkiv, so it gets a link to take to a computer instead of a file.
// Hero.astro also prints this function into the page as it stands: keep it free of outside names.
export function detectOS(nav, coarsePointer) {
  const ua = nav.userAgent || '';
  if (/iPhone|iPad|iPod|Android/i.test(ua)) return 'phone';
  // iPads introduce themselves as Macs. Touch alone won't tell them apart from a Mac with a
  // touch screen, but only on the iPad is the finger the main pointer.
  if (/Macintosh/.test(ua)) return nav.maxTouchPoints > 1 && coarsePointer ? 'phone' : 'mac';
  if (/Windows NT/.test(ua)) return 'win';
  return 'other';
}

// { tag, mac: {url, bytes} | null, win: … } or null. A null leaves the button on GitHub's release
// page: no file, two candidates or an address elsewhere are all reasons not to guess.
export function pickAssets(release) {
  if (!release || typeof release.tag_name !== 'string' || !Array.isArray(release.assets)) return null;
  const pick = (ending) => {
    const hits = release.assets.filter((a) => String(a.name).endsWith(ending));
    if (hits.length !== 1) return null;
    const { browser_download_url: url, size } = hits[0];
    return String(url).startsWith(FILES) && size > 0 ? { url, bytes: size } : null;
  };
  return { tag: release.tag_name, mac: pick(ENDINGS.mac), win: pick(ENDINGS.win) };
}

// Decimal, as Finder and the browser's download list show it.
export function formatMB(bytes) {
  return `${Math.round(bytes / 1e6)} MB`;
}
