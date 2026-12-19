import assert from 'node:assert/strict';
import {networkInterfaces} from 'node:os';
import {measure, requireIsolation} from './runner.mjs';

await requireIsolation();
assert(Object.values(networkInterfaces()).flat().every(entry => entry.internal));
const root = 'https://audit.example/';
const calls = [];
const respond = (contentType, body, status = 200, headers = {}) => ({status,
  headers: {'content-type': contentType, ...headers}, body: Buffer.from(body).toString('base64')});
const fixture = async ({url}) => {
  calls.push(url);
  if (url === `${root}start`) return respond('text/plain', '', 302, {location: root});
  if (url === root) return respond('text/html; charset=utf-8',
    '<!doctype html><html lang="en"><head><title>Raw fixture</title><meta name="viewport" content="width=device-width"></head><body><h1>Fixture</h1><script src="/render.js"></script><img alt="blocked fixture" src="https://other.example/image.png"></body></html>');
  if (url === `${root}render.js`) return respond('text/javascript', `
    document.title = 'Rendered fixture';
    document.head.insertAdjacentHTML('beforeend', '<meta name="robots" content="noindex"><script type="application/ld+json">{}</script>');
    document.body.insertAdjacentHTML('beforeend', '<a href="/next">Next</a>');`);
  return null;
};
for (const device of ['mobile', 'desktop']) {
  const start = performance.now();
  const result = await measure({url: `${root}start`, device}, fixture);
  assert(!result.lhr.runtimeError, JSON.stringify(result.lhr.runtimeError));
  assert.equal(result.lhr.configSettings.formFactor, device);
  assert.deepEqual(Object.keys(result.lhr.categories).sort(), ['accessibility', 'best-practices', 'performance', 'seo']);
  assert.equal(result.rendered.title, 'Rendered fixture');
  assert.equal(result.rendered.url, root);
  assert.equal(result.rendered.meta_noindex, 1);
  assert.equal(result.rendered.jsonld_count, 1);
  assert.equal(result.rendered.href_count, 1);
  assert(calls.includes(`${root}render.js`));
  assert(calls.includes('https://other.example/image.png'));
  assert(result.gateway_blocked > 0);
  console.log(JSON.stringify({device, browser: result.browser_version, lighthouse: result.lhr.lighthouseVersion,
    elapsed_ms: Math.round(performance.now() - start), intercepted: result.gateway_attempted, blocked: result.gateway_blocked}));
}