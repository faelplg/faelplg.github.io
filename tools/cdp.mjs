// Copied from fael-tech-design-system/tools/cdp.mjs (itself from the Demerzel
// and AIKM test harnesses). Changes for this site: this header, the usage
// example, a built-in Node static server instead of scripts/serve.py, ROOT one
// level up (tools/), and external requests blocked so a run never touches the
// network (fonts fall back to the local stacks in brand/tokens.css).

// Harness for the browser checks: a local server and headless Chrome,
// with no dependencies. It talks to Chrome through the DevTools protocol, using Node's own
// fetch and WebSocket (22+).
//
//   const server = await startServer();
//   const browser = await launch(server.base);
//   const page = await browser.open('boletins/2026-11.html', { width: 375 });
//
// Variables: CHROME (path of the executable), SITE_ROOT (folder to serve,
// default the repository root; used to measure another checkout, such as master).

import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, extname, join, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

export const ROOT = resolve(process.env.SITE_ROOT || resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const CHROME = process.env.CHROME || [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
].find(existsSync);

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

// Named keys: key -> [code, windowsVirtualKeyCode, text]
const NAMED = {
  Tab: ['Tab', 9],
  Enter: ['Enter', 13, '\r'],
  Escape: ['Escape', 27],
  Backspace: ['Backspace', 8],
  ' ': ['Space', 32, ' '],
  ArrowLeft: ['ArrowLeft', 37],
  ArrowUp: ['ArrowUp', 38],
  ArrowRight: ['ArrowRight', 39],
  ArrowDown: ['ArrowDown', 40],
  Home: ['Home', 36],
  End: ['End', 35],
};

const TYPES = {
  '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8', '.json': 'application/json', '.svg': 'image/svg+xml',
  '.png': 'image/png', '.webp': 'image/webp', '.jpg': 'image/jpeg', '.ico': 'image/x-icon', '.txt': 'text/plain; charset=utf-8',
};

// Serves ROOT on a free localhost port, like a static host: a folder answers
// with its index.html. /_vercel/* is injected by Vercel at deployment, so it
// answers with an empty script instead of a 404.
export function startServer() {
  const server = createServer(async (req, res) => {
    const path = decodeURIComponent(new URL(req.url, 'http://localhost').pathname);
    if (path.startsWith('/_vercel/')) {
      res.writeHead(200, { 'content-type': TYPES['.js'] });
      return res.end('');
    }
    let file = resolve(ROOT, `.${path}`);
    if (file !== ROOT && !file.startsWith(ROOT + sep)) {
      res.writeHead(403);
      return res.end();
    }
    if (path.endsWith('/')) file = join(file, 'index.html');
    try {
      const body = await readFile(file);
      res.writeHead(200, { 'content-type': TYPES[extname(file)] || 'application/octet-stream' });
      res.end(body);
    } catch {
      res.writeHead(404, { 'content-type': TYPES['.txt'] });
      res.end('not found');
    }
  });
  return new Promise((ready, failed) => {
    server.once('error', failed);
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      ready({ base: `http://127.0.0.1:${port}/`, stop: () => { server.closeAllConnections(); server.close(); } });
    });
  });
}

export function connect(url) {
  const socket = new WebSocket(url);
  const pending = new Map();
  const listeners = new Map();
  let id = 0;
  let failure = null;
  socket.addEventListener('message', (event) => {
    const message = JSON.parse(event.data);
    if (message.id) {
      const call = pending.get(message.id);
      if (!call) return;
      const { resolve, reject } = call;
      pending.delete(message.id);
      message.error ? reject(new Error(message.error.message)) : resolve(message.result);
    } else {
      for (const fn of listeners.get(message.method) || []) fn(message.params);
    }
  });
  return new Promise((ready, failed) => {
    const disconnected = () => {
      failure = new Error('connection to Chrome closed');
      for (const { reject } of pending.values()) reject(failure);
      pending.clear();
      failed(failure);
    };
    socket.addEventListener('error', disconnected);
    socket.addEventListener('close', disconnected);
    socket.addEventListener('open', () => ready({
      send: (method, params = {}) => new Promise((res, rej) => {
        if (failure) return rej(failure);
        const callId = ++id;
        pending.set(callId, { resolve: res, reject: rej });
        try {
          socket.send(JSON.stringify({ id: callId, method, params }));
        } catch (error) {
          pending.delete(callId);
          rej(error);
        }
      }),
      on: (method, fn) => listeners.set(method, [...(listeners.get(method) || []), fn]),
      close: () => socket.close(),
    }));
  });
}

class Page {
  constructor(cdp, targetId, base) {
    this.cdp = cdp;
    this.targetId = targetId;
    this.base = base;
    this.errors = [];
    cdp.on('Runtime.exceptionThrown', (p) => {
      const d = p.exceptionDetails;
      this.errors.push(d.exception?.description || d.text);
    });
    cdp.on('Runtime.consoleAPICalled', (p) => {
      if (p.type === 'error') this.errors.push(p.args.map((a) => a.value ?? a.description).join(' '));
    });
    // Network failure of the page itself (404); fonts and other domains stay out
    cdp.on('Log.entryAdded', ({ entry }) => {
      if (entry.level === 'error' && (!entry.url || entry.url.startsWith(base))) {
        this.errors.push(`${entry.text}${entry.url ? ` ${entry.url}` : ''}`);
      }
    });
  }

  async eval(expression) {
    const r = await this.cdp.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result.value;
  }

  // A real key press: native focus and the <dialog> react as to a keyboard.
  async key(key, mods = {}) {
    const [code, vk, text] = NAMED[key] || (key.length === 1
      ? [/[a-z]/i.test(key) ? `Key${key.toUpperCase()}` : /\d/.test(key) ? `Digit${key}` : '', key.toUpperCase().charCodeAt(0), key]
      : (() => { throw new Error(`unknown key: ${key}`); })());
    const modifiers = (mods.alt ? 1 : 0) | (mods.ctrl ? 2 : 0) | (mods.meta ? 4 : 0) | (mods.shift ? 8 : 0);
    const base = { key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, modifiers };
    // With Ctrl or Cmd the key is a shortcut, with no text inserted
    const typed = text && !mods.ctrl && !mods.meta;
    await this.cdp.send('Input.dispatchKeyEvent', { ...base, type: typed ? 'keyDown' : 'rawKeyDown', ...(typed ? { text } : {}) });
    await this.cdp.send('Input.dispatchKeyEvent', { ...base, type: 'keyUp' });
  }

  async type(text) {
    await this.cdp.send('Input.insertText', { text });
  }

  async click(selector) {
    const point = await this.eval(`(() => {
      const el = document.querySelector(${JSON.stringify(selector)});
      if (!el) return null;
      el.scrollIntoView({ block: 'center', inline: 'center' });
      const r = el.getBoundingClientRect();
      return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
    })()`);
    if (!point) throw new Error(`click: no element for ${selector}`);
    const mouse = { ...point, button: 'left', clickCount: 1 };
    await this.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', ...point });
    await this.cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', ...mouse });
    await this.cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', ...mouse });
  }

  async waitFor(expression, ms = 3000) {
    const deadline = Date.now() + ms;
    while (Date.now() < deadline) {
      if (await this.eval(`Boolean(${expression})`).catch(() => false)) return;
      await sleep(25);
    }
    throw new Error(`waitFor timed out after ${ms} ms: ${expression}`);
  }

  async goto(hash) {
    await this.eval(`location.hash = ${JSON.stringify(hash)}`);
    await this.eval('new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))');
  }

  async close() {
    this.cdp.close();
    await fetch(`http://127.0.0.1:${this.port}/json/close/${this.targetId}`).catch(() => {});
  }
}

// Short description of the focused element: tag#id[data-slot]
export function focused(page) {
  return page.eval(`(() => {
    const el = document.activeElement;
    if (!el) return 'none';
    return el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
      (el.dataset.slot ? '[' + el.dataset.slot + ']' : '');
  })()`);
}

export async function launch(base) {
  if (!CHROME) throw new Error('Chrome not found: set its path in CHROME');
  const profile = await mkdtemp(join(tmpdir(), 'fael-tech-a11y-'));
  const chrome = spawn(CHROME, [
    '--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`,
    '--hide-scrollbars', '--no-first-run', '--no-sandbox', '--enable-unsafe-swiftshader', 'about:blank',
  ], { stdio: ['ignore', 'ignore', 'pipe'], detached: true });
  // Chrome opens child processes (renderer, GPU, zygote). In their own group,
  // ending the group takes them all; killing only the main one leaves orphans writing to the profile.
  const killAll = () => {
    try {
      process.kill(-chrome.pid, 'SIGKILL');
    } catch {
      chrome.kill('SIGKILL');
    }
  };
  // The children may drop files in the profile for a moment after they exit
  const removeProfile = () => rm(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  let stderr = '';
  let spawnError;
  chrome.stderr.on('data', (chunk) => { stderr += chunk; });
  chrome.once('error', (error) => { spawnError = error; });
  const exited = new Promise((done) => {
    chrome.once('exit', done);
    chrome.once('error', done);
  });
  const closed = new Promise((done) => chrome.once('close', done));
  let port;

  // Chrome picks a free port and records it in the temporary profile.
  // A cold CI runner can take more than 10s to start Chrome, so the wait is a generous deadline.
  const deadline = Date.now() + 30_000;
  try {
    for (;;) {
      if (spawnError || chrome.exitCode !== null || chrome.signalCode !== null || Date.now() > deadline) {
        throw new Error('Chrome did not open the debugging port');
      }
      try {
        const activePort = await readFile(join(profile, 'DevToolsActivePort'), 'utf8');
        port = Number(activePort.split('\n')[0]);
        if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('invalid port');
        const response = await fetch(`http://127.0.0.1:${port}/json/version`);
        if (response.ok) break;
      } catch {
        // The file and the endpoint may become ready at different moments.
      }
      await sleep(200);
    }
  } catch (error) {
    const status = spawnError ? spawnError.message
      : chrome.exitCode !== null ? `code ${chrome.exitCode}`
      : chrome.signalCode ? `signal ${chrome.signalCode}` : 'process still running';
    killAll();
    await exited;
    chrome.stderr.destroy();
    await closed;
    await removeProfile();
    throw new Error(`${error.message} (${CHROME}; ${status})\nChrome stderr:\n${stderr.trim() || '(empty)'}`);
  }

  return {
    async open(path, { width = 1280, height = 800, reducedMotion = false, colorScheme = 'light' } = {}) {
      const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: 'PUT' })).json();
      const cdp = await connect(target.webSocketDebuggerUrl);
      const page = new Page(cdp, target.id, base);
      page.port = port;
      await Promise.all(['Page', 'Runtime', 'Log'].map((domain) => cdp.send(`${domain}.enable`)));
      // Only the local server answers: fonts and any other host fail fast, so the
      // measurement is the same offline, on a laptop and on the CI runner
      cdp.on('Fetch.requestPaused', ({ requestId, request }) => {
        const local = request.url.startsWith(base) || request.url.startsWith('data:');
        cdp.send(local ? 'Fetch.continueRequest' : 'Fetch.failRequest',
          local ? { requestId } : { requestId, errorReason: 'BlockedByClient' }).catch(() => {});
      });
      await cdp.send('Fetch.enable', { patterns: [{ urlPattern: '*' }] });
      await cdp.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false });
      await cdp.send('Emulation.setFocusEmulationEnabled', { enabled: true });
      await cdp.send('Emulation.setEmulatedMedia', {
        features: [
          { name: 'prefers-reduced-motion', value: reducedMotion ? 'reduce' : 'no-preference' },
          { name: 'prefers-color-scheme', value: colorScheme },
        ],
      });
      const loaded = new Promise((done) => cdp.on('Page.loadEventFired', done));
      await cdp.send('Page.navigate', { url: new URL(path, base).href });
      await loaded;
      await page.eval('document.fonts.ready.then(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))))');
      return page;
    },
    async close() {
      killAll();
      await exited;
      chrome.stderr.destroy();
      await closed;
      await removeProfile();
    },
  };
}
