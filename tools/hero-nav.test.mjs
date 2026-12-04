// The hero nav checks catch what they are meant to catch.
//
//   node --test "tools/*.test.mjs"
//
// Each test opens a real site page in headless Chrome, injects CSS that breaks
// one criterion, and expects the check to report it. The unbroken page passes.
// Adapted from fael-tech-design-system/tools/hero-nav.test.mjs; one page per
// check keeps the suite short.

import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { launch, startServer } from './cdp.mjs';
import { measure } from './check-hero-nav-targets.mjs';
import { audit } from './check-hero-nav-axe.mjs';
import { hasFocusRule, tabPass } from './check-hero-nav-focus.mjs';

const HOME = ['/'];
let server;
let browser;
before(async () => {
  server = await startServer();
  browser = await launch(server.base);
});
after(async () => {
  await browser?.close();
  server?.stop();
});

const problemsOf = (runs) => runs.flatMap((r) => [...r.problems, ...r.errors]);
const targets = (css) => measure(browser, { css, pages: HOME }).then(problemsOf);

test('targets: the home page passes in every bar state', async () => {
  assert.deepEqual(await targets(''), []);
});

test('targets: a 17 px section link fails at 1280 px only', async () => {
  // The closed menu is the desktop bar; the open panel pads its links in main.css
  const found = await targets('.site-menu[data-open="false"] .ds-hero__nav a:not(.site-flag) { padding-block: 0; margin-block: 0; }');
  assert.ok(found.some((p) => p.startsWith('/ 1280px: "Início" is')), found.join('\n'));
  assert.ok(found.every((p) => p.startsWith('/ 1280px:')), found.join('\n'));
});

test('targets: a 20 px wordmark fails in every state', async () => {
  const found = await targets('.ds-hero__brand { padding-block: 0; margin-block: 0; }');
  for (const state of ['1280px', '375px', '375px menu open']) {
    assert.ok(found.some((p) => p.startsWith(`/ ${state}: "fael.tech" is`)), found.join('\n'));
  }
});

test('targets: the flag link without its hit area (28x22) fails', async () => {
  const found = await targets('.ds-hero__nav a.site-flag { padding: var(--ft-space-1) !important; margin-block: 0 !important; }');
  assert.ok(found.includes('/ 1280px: "Read in English" is 28x22, under 24x24'), found.join('\n'));
  assert.ok(found.includes('/ 375px menu open: "Read in English" is 28x22, under 24x24'), found.join('\n'));
});

test('targets: a 23.96 px link fails, with no rounding up to 24', async () => {
  const css = '.site-menu[data-open="false"] .ds-hero__nav a:not(.site-flag) { display: inline-block; padding-block: 0; height: 23.96px; }';
  const found = await targets(css);
  // Chrome snaps the height to 1/64 px (23.953); rounded to one decimal it would read 24.0 and pass
  assert.ok(found.some((p) => /^\/ 1280px: "Início" is [\d.]+x23\.9\d, under 24x24$/.test(p)), found.join('\n'));
});

test('targets: a hit area that makes the bar taller fails as a layout move', async () => {
  const found = await targets('.ds-hero__brand { min-height: 40px; padding-block: 0; margin-block: 0; }');
  assert.ok(found.some((p) => p.startsWith('/ 375px: barHeight moved')), found.join('\n'));
  assert.ok(found.some((p) => p.startsWith('/ 375px: bodyTop moved')), found.join('\n'));
});

test('targets: sideways scroll at 375 px fails', async () => {
  const found = await targets('.site-container { min-width: 600px; }');
  assert.ok(found.includes('/ 375px: the page scrolls sideways'), found.join('\n'));
});

test('axe: target-size passes on the home page in every bar state', async () => {
  const runs = await audit(browser, { pages: HOME });
  assert.deepEqual(problemsOf(runs), []);
  assert.ok(runs.every((r) => r.result.passes.length > 0));
});

test('axe: undersized links stacked with no spacing fail target-size', async () => {
  const css = '.site-menu:not([data-open="false"]) .ds-hero__nav a:not(.site-flag) { padding-block: 0 !important; }';
  const found = problemsOf(await audit(browser, { css, pages: HOME }));
  assert.ok(found.some((p) => p.startsWith('/ 375px menu open: violation')), found.join('\n'));
});

test('focus: the home page passes in light and dark', async () => {
  const passes = await tabPass(browser, { pages: HOME });
  assert.deepEqual(passes.flatMap((p) => [...p.problems, ...p.errors]), []);
  assert.notEqual(passes[0].pass.accent, passes[1].pass.accent, 'dark did not change --ft-accent');
});

test('focus: a 1 px outline fails in both schemes', async () => {
  const passes = await tabPass(browser, { css: ':focus-visible { outline-width: 1px; }', pages: HOME });
  for (const p of passes) assert.ok(p.problems.some((m) => m.includes('under 2px')), p.problems.join('\n'));
});

test('focus: outline none on the section links fails', async () => {
  const passes = await tabPass(browser, { css: '.ds-hero__nav a:focus-visible { outline: none; }', pages: HOME });
  assert.ok(passes.every((p) => p.problems.length >= 7), passes.map((p) => p.problems.join('\n')).join('\n'));
});

test('focus: the site.css rule is recognized and its loss is caught', () => {
  const rule = ':focus-visible { outline: 2px solid var(--ft-accent); outline-offset: 2px; }';
  assert.ok(hasFocusRule(`a { color: red; }\n${rule}\n`));
  assert.ok(!hasFocusRule(rule.replace('2px solid', '1px solid')));
  assert.ok(!hasFocusRule(rule.replace('outline-offset: 2px', 'outline-offset: 0')));
  assert.ok(!hasFocusRule(`/* ${rule} */`));
});
