"""Bounded raw HTML facts from the same parser that extracts the crawl graph."""
import hashlib
import json
import re
from collections import Counter
from urllib.parse import urljoin

from backlink_targets import page_url
from backlink_verify import Anchors

EXCLUDED = {'template', 'noscript', 'svg', 'script', 'style'}
TEXT_FIELDS = {'title', 'h1'}
SAMPLE_LIMIT = 4


def reject_constant(value):
    raise ValueError(value)


def text_key(text):
    clean = ' '.join(text.split()).casefold()
    return hashlib.sha256(clean.encode()).hexdigest() if clean else None


class AuditPage(Anchors):
    def __init__(self, url, collect_text=False):
        super().__init__(url, collect_text)
        self.tags = Counter()
        self.empty = Counter()
        self.keys = {}
        self.lengths = {}
        self.canonical_links = []
        self.noindex = False
        self.lang = False
        self.capture = None

    def record(self, field, text):
        value = ' '.join(text.split())
        self.empty[field] += not value
        if field not in self.lengths:
            self.lengths[field] = len(value)
            self.keys[field] = text_key(value)

    def finish(self):
        if not self.capture:
            return
        tag, chunks = self.capture
        text = ''.join(chunks)
        if tag == 'script':
            try:
                json.loads(text, parse_constant=reject_constant)
            except (ValueError, RecursionError):
                self.tags['invalid_jsonld'] += 1
        else:
            self.record(tag, text)
        self.capture = None

    def handle_starttag(self, tag, items):
        if not EXCLUDED.intersection(self.stack):
            values = dict(items)
            if tag == 'html' and not self.tags['html']:
                self.lang = bool((values.get('lang') or '').strip())
                self.tags['html'] += 1
            elif tag in TEXT_FIELDS or (tag == 'script' and (values.get('type') or '').strip().lower() == 'application/ld+json'):
                self.finish()
                self.tags['jsonld' if tag == 'script' else tag] += 1
                self.capture = (tag, [])
            elif tag == 'meta':
                name = (values.get('name') or '').strip().lower()
                content = values.get('content') or ''
                if name in {'description', 'viewport'}:
                    self.tags[name] += 1
                    self.record(name, content)
                elif name == 'robots':
                    self.noindex |= bool({'noindex', 'none'} & set(re.split(r'[,\s]+', content.lower())))
            elif tag == 'link' and 'canonical' in (values.get('rel') or '').lower().split():
                self.tags['canonical'] += 1
                if len(self.canonical_links) < SAMPLE_LIMIT:
                    self.canonical_links.append((values.get('href') or '').strip())
            elif tag == 'img':
                self.tags['images'] += 1
                if values.get('alt') is None:
                    self.tags['missing_alt'] += 1
        super().handle_starttag(tag, items)

    def handle_data(self, text):
        super().handle_data(text)
        if self.capture and (self.capture[0] == 'script' or not EXCLUDED.intersection(self.stack)):
            self.capture[1].append(text)

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if self.capture and self.capture[0] not in self.stack:
            self.finish()

    def facts(self):
        self.finish()
        canonicals = []
        for href in self.canonical_links:
            try:
                canonicals.append(page_url(urljoin(self.base or self.url, href))[0] if href else None)
            except ValueError:
                canonicals.append(None)
        return {'counts': dict(self.tags), 'empty': dict(self.empty), 'length': self.lengths,
                'canonical': canonicals, 'locale_declared': self.lang, 'noindex': self.noindex,
                'duplicate_keys': {field: self.keys[field] for field in (*sorted(TEXT_FIELDS), 'description')
                                   if self.tags[field] == 1 and self.keys.get(field)}}


def header_noindex(value):
    # Colon-valued directives and bot-specific groups are not generic noindex evidence.
    generic = True
    for piece in value.lower().split(','):
        token = piece.strip()
        if ':' in token:
            name, token = (part.strip() for part in token.split(':', 1))
            if name in {'max-snippet', 'max-image-preview', 'max-video-preview', 'unavailable_after'}:
                continue
            generic = False
        if generic and token in {'noindex', 'none'}:
            return True
    return False
