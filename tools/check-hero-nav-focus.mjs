// Keyboard focus outline (WCAG 2.2 SC 2.4.7 and 2.4.11).
//
//   node tools/check-hero-nav-focus.mjs
//
// Two parts, both must pass (exit 1 otherwise):
// 1. assets/site.css still has the rule
//    :focus-visible { outline: 2px solid var(--ft-accent); outline-offset: 2px; }
// 2. A Tab pass over / and /boletins/2026-11.html, served locally, in headless
//    Chrome at 1280 px with prefers-color-scheme light and dark: Tab runs through
//    the whole page until focus wraps, every focused control has a visible
//    outline of at least 2 px in --ft-accent, and every link and button of
//    .ds-hero__bar gets focus.
// Adapted from fael-tech-design-system/tools/check-hero-nav-focus.mjs (from
// the Cdo audit script focus.js: same Tab loop and computed-style test), run on
// the real site pages instead of the design system fixture.
// Variables: CHROME (path of the executable), SITE_ROOT (folder to serve).

import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { ROOT, launch, startServer } from './cdp.mjs';

export const PAGES = ['/', '/boletins/2026-11.html'];
export const SCHEMES = ['light', 'dark'];
export const MIN_OUTLINE = 2;
// Upper bound on Tab presses per page; the pass stops earlier when focus wraps
const MAX_TABS = 400;

// The global rule, whitespace-insensitive and with the declarations in this order
export const FOCUS_RULE = /(^|[}\s])::?focus-visible\s*\{\s*outline:\s*2px\s+solid\s+var\(--ft-accent\)\s*;\s*outline-offset:\s*2px\s*;?\s*\}/m;

export function hasFocusRule(css) {
  return FOCUS_RULE.test(css.replace(/\/\*[\s\S]*?\*\//g, ''));
}

// Runs in the page after each Tab: the focused element and its outline
const FOCUSED = `(() => {
  const e = document.activeElement;
  if (!e || e === document.body) return null;
  const c = getComputedStyle(e);
  const all = [...document.querySelectorAll('*')];
  return {
    label: (e.textContent || e.title || e.querySelector('img')?.alt || e.className).trim().replace(/\\s+/g, ' ').slice(0, 28),
    order: all.indexOf(e),
    inBar: Boolean(e.closest('.ds-hero__bar')),
    index: [...document.querySelectorAll('.ds-hero__bar a[href], .ds-hero__bar button')].indexOf(e),
    style: c.outlineStyle,
    width: parseFloat(c.outlineWidth),
    color: c.outlineColor,
  };
})()`;

// Bar controls that can take focus at this width (the closed menu hides the section links)
const BAR_COUNT = `[...document.querySelectorAll('.ds-hero__bar a[href], .ds-hero__bar button')]
  .filter((e) => e.getClientRects().length > 0).length`;

// Problems in one Tab pass
export function problems(pass, where) {
  const out = [];
  for (const f of pass.focused) {
    if (f.style === 'none' || !(f.width >= MIN_OUTLINE)) {
      out.push(`${where}: "${f.label}" focused with outline ${f.style} ${f.width}px, under ${MIN_OUTLINE}px`);
    } else if (f.color !== pass.accent) {
      out.push(`${where}: "${f.label}" outline is ${f.color}, not --ft-accent (${pass.accent})`);
    }
  }
  if (!pass.wrapped) out.push(`${where}: focus did not wrap within ${MAX_TABS} Tab presses`);
  const reached = new Set(pass.focused.filter((f) => f.inBar).map((f) => f.index));
  if (pass.barCount === 0) out.push(`${where}: no link or button in .ds-hero__bar`);
  else if (reached.size < pass.barCount) {
    out.push(`${where}: Tab reached ${reached.size} of ${pass.barCount} hero bar controls`);
  }
  return out;
}

// One Tab pass per page and scheme; `css` is injected after load (used by the tests)
export async function tabPass(browser, { css = '', pages = PAGES } = {}) {
  const passes = [];
  for (const path of pages) {
    for (const scheme of SCHEMES) {
      const where = `${path} ${scheme}`;
      const page = await browser.open(path, { width: 1280, height: 900, colorScheme: scheme });
      try {
        if (css) {
          await page.eval(`(() => { const s = document.createElement('style');
            s.textContent = ${JSON.stringify(css)}; document.head.append(s); })()`);
        }
        const accent = await page.eval(`(() => { const p = document.createElement('i');
          p.style.color = 'var(--ft-accent)'; document.body.append(p);
          const c = getComputedStyle(p).color; p.remove(); return c; })()`);
        const focused = [];
        let wrapped = false;
        for (let i = 0; i < MAX_TABS; i++) {
          await page.key('Tab');
          const f = await page.eval(FOCUSED);
          if (!f) {
            // Focus left the document (past the last control): the pass is complete
            if (focused.length) { wrapped = true; break; }
            continue;
          }
          if (focused.length && f.order === focused[0].order) { wrapped = true; break; }
          focused.push(f);
        }
        const pass = { focused, accent, wrapped, barCount: await page.eval(BAR_COUNT) };
        passes.push({ where, pass, problems: problems(pass, where), errors: page.errors.map((e) => `${where}: page error: ${e}`) });
      } finally {
        await page.close();
      }
    }
  }
  return passes;
}

async function main() {
  const started = Date.now();
  let failed = 0;
  const css = await readFile(join(ROOT, 'assets/site.css'), 'utf8');
  if (hasFocusRule(css)) {
    console.log('PASS assets/site.css has :focus-visible { outline: 2px solid var(--ft-accent); outline-offset: 2px; }');
  } else {
    console.log('FAIL assets/site.css lost :focus-visible { outline: 2px solid var(--ft-accent); outline-offset: 2px; }');
    failed++;
  }

  const server = await startServer();
  let browser;
  try {
    browser = await launch(server.base);
    for (const { where, pass, problems: found, errors } of await tabPass(browser)) {
      const ok = pass.focused.filter((f) => f.style !== 'none' && f.width >= MIN_OUTLINE).length;
      const widths = [...new Set(pass.focused.map((f) => `${f.width}px ${f.style}`))].join(', ');
      console.log(`## ${where}  accent ${pass.accent}: ${ok} of ${pass.focused.length} focused controls with an outline of at least ${MIN_OUTLINE} px (${widths})`);
      for (const f of pass.focused.filter((x) => x.inBar)) {
        console.log(`  bar "${f.label}" outline ${f.width}px ${f.style} ${f.color}`);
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
  console.log(failed ? `\n${failed} problem(s) (${seconds} s)` : `\nok: every focused control has an outline of at least ${MIN_OUTLINE} px, light and dark (${seconds} s)`);
  process.exitCode = failed ? 1 : 0;
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) await main();
