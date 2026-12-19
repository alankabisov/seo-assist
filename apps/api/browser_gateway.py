"""Read-only, job-scoped HTTP egress for a browser with no network interfaces."""
import base64
import hmac
import json
import os
import time
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingMixIn, UnixStreamServer
from threading import BoundedSemaphore, Lock
from urllib.parse import urljoin, urlsplit

import httpx
from protego import Protego

from backlink_targets import page_url
from backlink_verify import MAX_ROBOTS, UA, bounded_body, pinned_get, pinned_stream, retry_after

RESOURCE_BYTES = 1 << 20
TOTAL_BYTES = 12 << 20
MAX_REQUESTS = 120
SAFE_HEADERS = {'content-type', 'location', 'x-robots-tag', 'cache-control', 'last-modified', 'etag',
                'content-security-policy', 'permissions-policy', 'x-content-type-options', 'x-frame-options',
                'cross-origin-resource-policy', 'cross-origin-opener-policy', 'cross-origin-embedder-policy'}
REDIRECTS = {301, 302, 303, 307, 308}


class BrowserGateway:
    def __init__(self, client, host, token, seconds=70):
        self.client, self.host, self.token = client, host, token
        self.until = time.monotonic() + seconds
        self.requests, self.available = 0, TOTAL_BYTES
        self.next = self.blocked_until = 0
        self.policies = {}
        self.guard = Lock()
        self.active = True

    def stop(self):
        with self.guard:
            self.active = False

    def fetch(self, raw, token):
        if not isinstance(token, str) or len(token) != 64 or not token.isascii() or not hmac.compare_digest(token, self.token):
            return None
        try:
            url, host = page_url(raw)
            if host != self.host:
                return None
            portless_origin = f'{urlsplit(url).scheme}://{host}'
            with self.guard:
                if not self.active or self.requests >= MAX_REQUESTS or time.monotonic() >= self.until:
                    return None
                if portless_origin not in self.policies:
                    # A lost robots response must not turn into repeated fetches or permission to crawl.
                    self.policies[portless_origin] = None
                    code, headers, body = pinned_get(self.client, portless_origin + '/robots.txt', MAX_ROBOTS)
                    if code in (200, 404, 410):
                        self.policies[portless_origin] = Protego.parse(body.decode('utf-8-sig', errors='replace'))
                    if code in (429, 503):
                        self.blocked_until = max(self.blocked_until, time.monotonic() + retry_after(headers.get('Retry-After', '')))
                policy = self.policies[portless_origin]
                if policy is None or not policy.can_fetch(url, UA) or self.available <= 0:
                    return None
                rate = policy.request_rate(UA)
                delay = max(.25, policy.crawl_delay(UA) or 0, rate.seconds / max(rate.requests, 1) if rate else 0)
                now = time.monotonic()
                start = max(now, self.next, self.blocked_until)
                if start > min(self.until, now + 8) or delay > 20:
                    return None
                self.next = start + delay
                reservation = min(self.available, RESOURCE_BYTES)
                self.available -= reservation
                self.requests += 1
            return self._request(url, start, reservation)
        except (ValueError, OSError, httpx.HTTPError):
            return None

    def _request(self, url, start, reservation):
        used = 0
        try:
            time.sleep(max(0, start - time.monotonic()))
            with self.guard:
                if not self.active or not self.blocked_until <= time.monotonic() < self.until:
                    return None
            with pinned_stream(self.client, url) as response:
                status = response.status_code
                data = b''
                headers = {key: value for key, value in response.headers.items()
                           if key in SAFE_HEADERS and len(value) <= 4096}
                if status in REDIRECTS:
                    target, host = page_url(urljoin(url, headers['location'])) if 'location' in headers else ('', '')
                    if host != self.host:
                        return None
                    headers['location'] = target
                if status in (429, 503):
                    with self.guard:
                        self.blocked_until = max(self.blocked_until, time.monotonic() + retry_after(response.headers.get('Retry-After', '')))
                if status == 200:
                    used = reservation
                    data = bounded_body(response, reservation, seconds=8)
                    used = len(data)
                elif not 200 <= status <= 599 or status == 206:
                    return None
                return {'status': status, 'headers': headers, 'body': base64.b64encode(data).decode('ascii')}
        finally:
            with self.guard:
                self.available += reservation - used


class GatewayHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if self.path != '/fetch' or not 0 < length <= 8192:
                self.send_error(422)
                return
            args = json.loads(self.rfile.read(length))
            gate = self.server.gate
            result = gate.fetch(args.get('url'), args.get('token')) if gate and isinstance(args, dict) else None
            if result is None:
                self.send_response(403)
                self.end_headers()
                return
            body = json.dumps(result).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (ValueError, TimeoutError, ConnectionError):
            self.close_connection = True


class GatewayServer(ThreadingMixIn, UnixStreamServer):
    daemon_threads = True
    gate = None
    request_queue_size = 10

    def __init__(self, path):
        self.slots = BoundedSemaphore(4)
        if os.path.exists(path):
            os.unlink(path)
        super().__init__(path, GatewayHandler)
        os.chmod(path, 0o600)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        request.settimeout(6)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()