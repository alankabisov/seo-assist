import {createServer, request} from 'node:http';
import {networkInterfaces} from 'node:os';
import {mkdtemp, readFile, rm, unlink} from 'node:fs/promises';
import {desktopConfig, navigation} from 'lighthouse';
import puppeteer from 'puppeteer-core';

const IPC = '/ipc';
const CATEGORIES = ['performance', 'seo', 'accessibility', 'best-practices'];
const MAX_REPORT = 12 * 1024 * 1024;

export async function requireIsolation() {
  const status = await readFile('/proc/self/status', 'utf8');
  const entries = Object.values(networkInterfaces()).flat();
  if (process.getuid?.() === 0 || !/^CapEff:\s+0+$/m.test(status) || !/^NoNewPrivs:\s+1$/m.test(status) ||
      !/^Seccomp:\s+2$/m.test(status) || entries.some(entry => !entry.internal)) {
    throw new Error('Chrome requires a restricted, non-root container with network_mode: none');
  }
}

function gateway(payload) {
  return new Promise((resolve, reject) => {
    const body = Buffer.from(JSON.stringify(payload));
    const req = request({socketPath: `${IPC}/fetch.sock`, path: '/fetch', method: 'POST', agent: false,
      headers: {'Content-Type': 'application/json', 'Content-Length': body.length}}, res => {
      const chunks = [];
      let size = 0;
      res.on('data', chunk => {
        size += chunk.length;
        if (size > 2 * 1024 * 1024) res.destroy(new Error('Resource exceeds IPC budget'));
        else chunks.push(chunk);
      });
      res.on('error', reject);
      res.on('end', () => {
        try {
          if (res.statusCode !== 200) return resolve(null);
          resolve(JSON.parse(Buffer.concat(chunks)));
        } catch (error) { reject(error); }
      });
    });
    const timeout = setTimeout(() => req.destroy(new Error('Gateway deadline')), 15000);
    req.once('close', () => clearTimeout(timeout));
    req.on('error', reject);
    req.end(body);
  });
}

export async function measure({url, token, device}, fetch = gateway) {
  await requireIsolation();
  const profile = await mkdtemp('/tmp/seo-lh-');
  let browser;
  let escalated = false;
  let attempted = 0;
  let blocked = 0;
  const deadline = setTimeout(() => {
    escalated = true;
    browser?.process()?.kill('SIGKILL');
  }, 70000);
  try {
    browser = await puppeteer.launch({
      executablePath: process.env.CHROME_BIN || '/usr/bin/chromium', headless: true, pipe: true, defaultViewport: null,
      userDataDir: profile, timeout: 12000, protocolTimeout: 22000,
      env: {PATH: '/usr/bin:/bin', HOME: profile, LANG: 'C.UTF-8'},
      args: ['--disable-setuid-sandbox', '--disable-quic', '--no-proxy-server', '--disable-component-update', '--disable-background-networking'],
    });
    const browserVersion = await browser.version();
    const control = await browser.target().createCDPSession();
    await control.send('Browser.setDownloadBehavior', {behavior: 'deny'});
    await control.detach();
    const page = await browser.newPage();
    await page.setBypassServiceWorker(true);
    await page.setRequestInterception(true);
    page.on('request', async item => {
      const url = item.url();
      attempted += 1;
      try {
        const value = attempted <= 120 && item.method() === 'GET' && /^https?:\/\//i.test(url)
          ? await fetch({url, token}) : null;
        if (!value) {
          blocked += 1;
          await item.abort('blockedbyclient');
          return;
        }
        await item.respond({...value, body: Buffer.from(value.body, 'base64')});
      } catch {
        blocked += 1;
        await item.abort('failed').catch(() => {});
      }
    });
    const result = await navigation(page, url, {
      ...(device === 'desktop' ? {config: desktopConfig} : {}),
      flags: {onlyCategories: CATEGORIES, maxWaitForLoad: 28000, logLevel: 'error', locale: 'en'},
    });
    const lhr = result.lhr;
    const rendered = lhr.runtimeError ? null : await page.evaluate(() => {
      const elements = query => Array.from(document.querySelectorAll(query)).filter(node => !node.closest('template,noscript,svg'));
      const metas = name => elements('meta[name]').filter(node => node.name.trim().toLowerCase() === name);
      const description = metas('description');
      const robots = metas('robots');
      const canonical = elements('link[rel~="canonical" i]');
      const content = node => node?.getAttribute('content')?.slice(0, 500) ?? null;
      return {url: location.href.slice(0, 2048), title: document.title.slice(0, 500), title_count: elements('title').length,
        description: content(description[0]), description_count: description.length, robots: content(robots[0]),
        meta_noindex: Number(robots.some(node => node.content.toLowerCase().split(/[,\s]+/).some(token => token === 'noindex' || token === 'none'))),
        canonical: canonical[0]?.getAttribute('href')?.trim() ? canonical[0].href.slice(0, 2048) : null, canonical_count: canonical.length,
        h1_count: elements('h1').length, href_count: elements('a[href]').length,
        jsonld_count: elements('script[type]').filter(node => node.type.trim().toLowerCase() === 'application/ld+json').length};
    }).catch(() => null);
    return {browser_version: browserVersion, network_mode: 'same_host_get_gateway', gateway_attempted: attempted,
      gateway_blocked: blocked, lhr, rendered};
  } catch (error) {
    if (escalated) throw new Error('deadline');
    if (!browser) throw new Error('browser_unavailable');
    throw error;
  } finally {
    clearTimeout(deadline);
    if (browser) {
      const timeout = setTimeout(() => browser.process()?.kill('SIGKILL'), 3000);
      try { await browser.close(); } catch { browser.process()?.kill('SIGKILL'); } finally { clearTimeout(timeout); }
    }
    await rm(profile, {recursive: true, force: true});
  }
}

if (process.argv[1] === '/app/runner.mjs') {
  await requireIsolation();
  process.umask(0o077);
  const socket = `${IPC}/runner.sock`;
  await unlink(socket).catch(error => { if (error.code !== 'ENOENT') throw error; });
  let busy = false;
  const server = createServer({requestTimeout: 5000, headersTimeout: 5000, maxHeaderSize: 4096}, async (req, res) => {
    res.setHeader('Content-Type', 'application/json');
    if (req.method === 'GET' && req.url === '/health') return res.end('{"status":"isolated"}');
    if (req.method !== 'POST' || req.url !== '/run') return res.writeHead(404).end();
    if (busy) return res.writeHead(409).end();
    if (!(Number(req.headers['content-length']) > 0 && Number(req.headers['content-length']) <= 8192)) return res.writeHead(413).end();
    busy = true;
    try {
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      const data = JSON.parse(Buffer.concat(chunks));
      const url = new URL(data.url);
      if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password ||
          typeof data.token !== 'string' || !/^[a-f0-9]{64}$/.test(data.token) || !['mobile', 'desktop'].includes(data.device)) {
        return res.writeHead(422).end();
      }
      const body = JSON.stringify(await measure(data));
      if (Buffer.byteLength(body) > MAX_REPORT) return res.writeHead(422).end('{"error":"report_budget"}');
      return res.end(body);
    } catch (error) {
      const reason = ['browser_unavailable', 'deadline'].includes(error.message) ? error.message : 'measurement_failed';
      return res.writeHead(503).end(JSON.stringify({error: reason}));
    } finally { busy = false; }
  });
  server.listen(socket);
}
