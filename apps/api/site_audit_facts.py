"""Bounded raw HTML facts from the same parser that extracts the crawl graph."""
import hashlib
import json
import re
from collections import Counter
from urllib.parse import urljoin

from backlink_targets import page_url
from backlink_verify import Anchors

LANG_TAG = re.compile(r'[a-z]{2,8}(?:-[a-z0-9]{1,8})*|[ix](?:-[a-z0-9]{1,8})+', re.ASCII | re.I)
HEADING = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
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
        self.markup = Counter()
        self.alternates = []
        self.heading_level = None
        self.main_text = []

    def inspect_markup(self, tag, attrs):
        value = lambda key: (attrs.get(key) or '').strip()
        if tag == 'html' and not self.tags['html']:
            self.markup['lang_invalid'] += bool(value('lang') and not LANG_TAG.fullmatch(value('lang')))
        if tag == 'main':
            self.markup['main'] += 1
        if tag in HEADING:
            level = int(tag[1])
            self.markup['heading_skip'] += self.heading_level is not None and level > self.heading_level + 1
            self.heading_level = level
        if tag == 'meta':
            if value('http-equiv').lower() == 'refresh':
                self.markup['refresh'] += 1
            if value('name').lower() == 'viewport':
                self.markup['viewport_zoom_disabled'] += bool(re.search(r'(?:^|[,;])\s*user-scalable\s*=\s*(?:no|0)\s*(?:[,;]|$)', value('content'), re.I))
            prop = value('property').lower()
            if prop.startswith('og:'):
                self.markup['og'] += 1
                if prop in {'og:title', 'og:type', 'og:image', 'og:url'}:
                    self.markup[prop] += bool(value('content'))
        if tag == 'a' and 'href' in attrs:
            self.markup['anchor_href'] += 1
            self.markup['anchor_empty'] += not value('href')
            self.markup['anchor_script'] += value('href').lower().startswith('javascript:')
        if tag == 'img':
            self.markup['img_no_source'] += not (value('src') or value('srcset'))
            self.markup['img_no_dimensions'] += not ('width' in attrs and 'height' in attrs)
        if tag == 'link' and 'alternate' in value('rel').lower().split() and 'hreflang' in attrs:
            self.markup['hreflang'] += 1
            language = value('hreflang').lower()
            self.markup['hreflang_malformed'] += not (language == 'x-default' or LANG_TAG.fullmatch(language))
            if len(self.alternates) < 96:
                self.alternates.append((language, value('href')))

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
            self.inspect_markup(tag, values)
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
        if 'main' in self.stack and not (EXCLUDED | {'nav', 'aside', 'header', 'footer'}).intersection(self.stack) and text.strip():
            self.main_text.append(text)

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if self.capture and self.capture[0] not in self.stack:
            self.finish()

    def facts(self):
        self.finish()
        canonicals = [resolve_href(self.base or self.url, href) for href in self.canonical_links]
        keys = {field: self.keys[field] for field in (*sorted(TEXT_FIELDS), 'description')
                if self.tags[field] == 1 and self.keys.get(field)}
        if self.markup.get('main') == 1:
            main = ' '.join(' '.join(self.main_text).split())
            if len(main) >= 150:
                keys['main'] = text_key(main)
        return {'counts': dict(self.tags), 'empty': dict(self.empty), 'length': self.lengths,
                'canonical': canonicals, 'locale_declared': self.lang, 'noindex': self.noindex,
                'markup': dict(self.markup), 'alternates': [[lang, resolve_href(self.base or self.url, href)] for lang, href in self.alternates],
                'duplicate_keys': keys}


def resolve_href(base, href):
    try:
        return page_url(urljoin(base, href))[0] if href else None
    except ValueError:
        return None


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
