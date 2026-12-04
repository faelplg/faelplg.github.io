// Target size of the hero nav bar (WCAG 2.2 SC 2.5.8, 24 by 24 CSS px).
//
//   node tools/check-hero-nav-targets.mjs
//
// Serves the repository root locally and opens the eight pages in PAGES in
// headless Chrome, in three bar states: 1280 px, 375 px with the menu closed, and
// 375 px with the menu open (the panel with the section links and the language
// flag). It measures every visible link and button in .ds-hero__bar and exits 1
// if one is smaller than 24 by 24 CSS px (raw rect size, no rounding), if the
// page scrolls sideways at 375 px, if a page logs an error, or if the hit-area
// rules move the layout: the bar height, the hero body top and the hero height
// must be the same as with those rules switched off (BASELINE_CSS, the bar as on
// master before the hit areas).
//
// Only the bar is gated. Breadcrumbs, bulletin titles and tag chips are out of
// scope for this check; they are not measured.
//
// Adapted from fael-tech-design-system/tools/check-hero-nav-targets.mjs (same
// rect measurement and in-sentence exemption, from the Cdo audit script
// targets2.js), run on the real site pages instead of the design system fixture.
// Variables: CHROME (path of the executable), SITE_ROOT (folder to serve).

import { pathToFileURL } from 'node:url';
import { launch, startServer } from './cdp.mjs';

export const PAGES = [
  '/', '/sobre.html', '/longward.html', '/contato.html',
  '/estudos/', '/estudos/radiant.html', '/boletins/', '/boletins/2026-11.html',
];
// The menu button only shows on the narrow stage, so the open state is 375 px only
export const STATES = [
  { width: 1280, menu: false, name: '1280px' },
  { width: 375, menu: false, name: '375px' },
  { width: 375, menu: true, name: '375px menu open' },
];
export const MIN = 24;
// Layout positions may differ by less than this (subpixel noise), in CSS px
export const LAYOUT_EPSILON = 0.01;
// Switches off the hit-area growth: the wordmark and section links from hero.css,
// the flag link from main.css. With the menu open, main.css already pads the
// section links as on master, so only the closed menu loses that padding here.
export const BASELINE_CSS = `
.ds-hero__brand { min-height: 0 !important; padding-block: 0 !important; margin-block: 0 !important; }
.site-menu[data-open="false"] .ds-hero__nav a:not(.site-flag) { padding-block: 0 !important; margin-block: 0 !important; }
.ds-hero__nav a.site-flag { padding: var(--ft-space-1) !important; margin-block: 0 !important; }`;
const round = (n) => +n.toFixed(2);
const FRAMES = 'new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))';

// Runs in the page: the boxes that must not move when the hit areas grow
const LAYOUT = `(() => {
  const box = (s) => { const e = document.querySelector(s); return e ? e.getBoundingClientRect() : null; };
  const bar = box('.ds-hero__bar'), body = box('.ds-hero__body'), hero = box('.ds-hero');
  return { barHeight: bar?.height ?? null, bodyTop: body?.top ?? null, heroHeight: hero?.height ?? null };
})`;
const LAYOUT_NOW = `${LAYOUT}()`;

// Runs in the page. An anchor inside running text is exempt under SC 2.5.8,
// the same test as targets2.js: display inline and sibling text in the parent.
export const MEASURE = `(() => {
  const inSentence = (e) => {
    if (e.tagName !== 'A' || getComputedStyle(e).display !== 'inline') return false;
    return [...e.parentElement.childNodes]
      .some((n) => n !== e && n.nodeType === 3 && n.textContent.trim().length > 3);
  };
  const bar = document.querySelector('.ds-hero__bar');
  if (!bar) return { error: 'no .ds-hero__bar on the page' };
  const targets = [...bar.querySelectorAll('a[href], button')]
    .map((e) => ({ e, r: e.getBoundingClientRect() }))
    .filter(({ r }) => r.width > 0 && r.height > 0)
    .map(({ e, r }) => ({
      label: (e.textContent || e.title || e.querySelector('img')?.alt || e.className).trim().replace(/\\s+/g, ' ').slice(0, 28),
      w: r.width,
      h: r.height,
      inSentence: inSentence(e),
    }));
  return { targets, layout: (${LAYOUT})(), overflow: document.documentElement.scrollWidth > innerWidth };
})()`;

// Problems in one measurement: undersized targets, sideways scroll and layout moved by the hit areas
export function problems(result, where) {
  if (result.error) return [`${where}: ${result.error}`];
  const out = result.targets
    .filter((t) => !t.inSentence && (t.w < MIN || t.h < MIN))
    .map((t) => `${where}: "${t.label}" is ${round(t.w)}x${round(t.h)}, under ${MIN}x${MIN}`);
  if (result.targets.length === 0) out.push(`${where}: no visible target in .ds-hero__bar`);
  if (result.width <= 375 && result.overflow) out.push(`${where}: the page scrolls sideways`);
  if (result.menu && !result.menuOpened) out.push(`${where}: the menu did not open`);
  if (!result.baseline) out.push(`${where}: no baseline layout to compare with`);
  for (const [key, value] of Object.entries(result.layout)) {
    const before = result.baseline?.[key];
    if (value === null || before === null || before === undefined) continue;
    if (Math.abs(value - before) >= LAYOUT_EPSILON) {
      out.push(`${where}: ${key} moved from ${round(before)} to ${round(value)} px`);
    }
  }
  return out;
}

async function addStyle(page, css) {
  await page.eval(`(() => { const s = document.createElement('style');
    s.textContent = ${JSON.stringify(css)}; document.head.append(s); })()`);
  await page.eval(FRAMES);
}

// Opens a page in one bar state, ready to measure: the menu opened if asked and `css` injected
export async function openState(browser, path, { width, menu }, { css = '', colorScheme = 'light' } = {}) {
  const page = await browser.open(path, { width, height: 900, colorScheme });
  if (css) await addStyle(page, css);
  let menuOpened = false;
  if (menu) {
    await page.click('[data-menu-toggle]');
    menuOpened = await page.eval(`(async () => { await ${FRAMES};
      return document.querySelector('[data-menu]')?.dataset.open === 'true'; })()`);
  }
  return { page, menuOpened };
}

// Measures every page in every state; `css` is injected after load (used by the tests)
export async function measure(browser, { css = '', pages = PAGES, states = STATES } = {}) {
  const runs = [];
  for (const path of pages) {
    for (const state of states) {
      const where = `${path} ${state.name}`;
      const { page, menuOpened } = await openState(browser, path, state, { css });
      try {
        const result = await page.eval(MEASURE);
        Object.assign(result, { width: state.width, menu: state.menu, menuOpened });
        await addStyle(page, BASELINE_CSS);
        result.baseline = await page.eval(LAYOUT_NOW);
        runs.push({ path, state, where, result, problems: problems(result, where), errors: page.errors.map((e) => `${where}: page error: ${e}`) });
      } finally {
        await page.close();
      }
    }
  }
  return runs;
}

async function main() {
  const started = Date.now();
  const server = await startServer();
  let browser;
  let failed = 0;
  try {
    browser = await launch(server.base);
    for (const { where, result, problems: found, errors } of await measure(browser)) {
      const { layout: l, baseline: b } = result;
      console.log(`## ${where}  bar ${round(l?.barHeight)} px (baseline ${round(b?.barHeight)}), ` +
        `hero body at y=${round(l?.bodyTop)} (${round(b?.bodyTop)}), hero ${round(l?.heroHeight)} px (${round(b?.heroHeight)})`);
      for (const t of result.targets || []) {
        const ok = t.inSentence || (t.w >= MIN && t.h >= MIN);
        console.log(`  ${ok ? 'PASS' : 'FAIL'} "${t.label}" ${round(t.w)}x${round(t.h)}${t.inSentence ? ' (in sentence, exempt)' : ''}`);
      }
      for (const p of [...found, ...errors]) {
        console.log(`  FAIL ${p}`);
        failed++;
      }
    }
  } finally {
    await browser?.close();
    server.stop();
  }
  const seconds = ((Date.now() - started) / 1000).toFixed(1);
  console.log(failed ? `\n${failed} problem(s) (${seconds} s)` : `\nok: every hero bar target is at least ${MIN}x${MIN} CSS px (${seconds} s)`);
  process.exitCode = failed ? 1 : 0;
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) await main();
