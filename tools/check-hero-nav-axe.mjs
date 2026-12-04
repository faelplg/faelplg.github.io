// Official WCAG 2.2 SC 2.5.8 check of the hero nav bar, with axe-core.
//
//   node tools/check-hero-nav-axe.mjs
//
// Runs only the axe-core rule `target-size` (SC 2.5.8, Target Size Minimum),
// limited to .ds-hero__bar, on the same eight pages and three bar states as
// check-hero-nav-targets.mjs (1280 px, 375 px, 375 px with the menu open), in
// one headless Chrome over a local server. Exits 1 on any violation, on any
// result axe cannot decide (incomplete), or when the rule checks no target in
// the bar, so a selector drift cannot turn into a silent pass. This is not a
// full axe audit: no other rule runs and nothing outside the bar is checked.
// axe-core is a local devDependency (bun install).
// Variables: CHROME (path of the executable), SITE_ROOT (folder to serve).

import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { launch, startServer } from './cdp.mjs';
import { PAGES, STATES, openState } from './check-hero-nav-targets.mjs';

export const RULE = 'target-size';
const AXE = createRequire(import.meta.url).resolve('axe-core/axe.min.js');

// Runs in the page after axe is loaded: the target-size results inside the bar
const RUN = `(async () => {
  const r = await axe.run({ include: [['.ds-hero__bar']] }, {
    runOnly: { type: 'rule', values: [${JSON.stringify(RULE)}] },
    resultTypes: ['violations', 'incomplete', 'passes'],
  });
  const nodes = (list) => list.flatMap((rule) => rule.nodes.map((n) => ({
    target: n.target.join(' '),
    html: n.html.replace(/\\s+/g, ' ').slice(0, 90),
    summary: (n.failureSummary || n.any.map((c) => c.message).join('; ')).replace(/\\s+/g, ' '),
  })));
  return {
    version: axe.version,
    violations: nodes(r.violations),
    incomplete: nodes(r.incomplete),
    passes: nodes(r.passes),
  };
})()`;

export function problems(result, where) {
  const out = [];
  for (const n of result.violations) out.push(`${where}: violation ${n.target}: ${n.summary}`);
  for (const n of result.incomplete) out.push(`${where}: incomplete ${n.target}: ${n.summary}`);
  if (result.passes.length + result.violations.length + result.incomplete.length === 0) {
    out.push(`${where}: ${RULE} checked no target in .ds-hero__bar`);
  }
  return out;
}

// axe on every page in every state; `css` is injected after load (used by the tests)
export async function audit(browser, { css = '', pages = PAGES, states = STATES } = {}) {
  const source = await readFile(AXE, 'utf8');
  const runs = [];
  for (const path of pages) {
    for (const state of states) {
      const where = `${path} ${state.name}`;
      const { page } = await openState(browser, path, state, { css });
      try {
        await page.eval(`${source}\n;void 0`);
        const result = await page.eval(RUN);
        runs.push({ where, result, problems: problems(result, where), errors: page.errors.map((e) => `${where}: page error: ${e}`) });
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
  let version = '';
  try {
    browser = await launch(server.base);
    for (const { where, result, problems: found, errors } of await audit(browser)) {
      version = result.version;
      console.log(`## ${where}  ${result.passes.length} pass, ${result.violations.length} violation(s), ${result.incomplete.length} incomplete`);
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
  console.log(failed ? `\n${failed} problem(s), axe-core ${version} (${seconds} s)`
    : `\nok: axe-core ${version} ${RULE} (WCAG 2.2 SC 2.5.8) passes on every hero bar target (${seconds} s)`);
  process.exitCode = failed ? 1 : 0;
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) await main();
