import json
import unittest
from copy import deepcopy

from site_audit import evaluate
from site_audit_diff import compare_site_audits
from test_site_audit import HOST, HTML, ROOT, page


def saved(pages, *, complete=True, edges=(), sitemaps=(), sitemap_urls=(), outgoing=()):
    report = {'scope': HOST, 'checked': pages, 'coverage_complete': complete, 'max_pages': 16, 'max_external': 8,
              'attempted': len(pages), 'remaining_known': 0 if complete else 1, 'sitemap_read': True,
              'edges': [{'source_url': src, 'target_url': dst} for src, dst in edges], 'sitemaps': list(sitemaps),
              'sitemap_urls': list(sitemap_urls), 'outgoing_checks': list(outgoing)}
    report['technical'] = evaluate(report)
    return json.loads(json.dumps(report))


def by_url(diff, rule_id):
    return {row['entity']['url']: row for row in diff['changes'] if row['rule_id'] == rule_id}


class SiteAuditDiffTests(unittest.TestCase):
    def test_selective_changes_require_an_observed_state_on_the_same_rule_and_page(self):
        def title(path, value):
            tag = '' if value is None else f'<title>{value}</title>'
            return page(ROOT + path, HTML.replace('<title>Title</title>', tag))

        previous = saved([title('fixed', ''), title('regressed', 'OK'), title('persistent', ''), title('removed-title', ''),
                          title('longer', 'a' * 70), title('shorter', 'a' * 90),
                          page(ROOT + 'first-measurement', None, status=None, state='unavailable')])
        current = saved([title('fixed', 'OK'), title('regressed', ''), title('persistent', ''), title('removed-title', None),
                         title('longer', 'a' * 90), title('shorter', 'a' * 70),
                         title('first-measurement', ''), title('first-observation', '')])
        inputs = deepcopy((previous, current))
        diff = compare_site_audits(previous, current)
        self.assertTrue(diff['comparable'])
        self.assertEqual((previous, current), inputs)
        self.assertEqual(diff, json.loads(json.dumps(diff)))
        empty = by_url(diff, 'ONPAGE.TITLE_EMPTY')
        for path, expected in {
            'fixed': ('resolved', 'fail', 'pass'), 'regressed': ('new', 'pass', 'fail'),
            'persistent': ('persistent', 'fail', 'fail'), 'removed-title': ('not_comparable', 'fail', 'not_applicable'),
            'first-measurement': ('unchecked', 'not_measured', 'fail'), 'first-observation': ('unchecked', 'absent', 'fail'),
        }.items():
            with self.subTest(path=path):
                change = empty[ROOT + path]
                self.assertEqual((change['status'], change['previous']['state'], change['current']['state']), expected)
        long = by_url(diff, 'ONPAGE.TITLE_LONG')
        self.assertEqual(long[ROOT + 'longer']['status'], 'worsened')
        self.assertEqual(long[ROOT + 'shorter']['status'], 'improved')
        self.assertEqual(long[ROOT + 'shorter']['current']['evidence']['characters'], 70)
        self.assertEqual(sum(diff['counts'].values()), len(diff['changes']))
        self.assertTrue(all(row['state'] == 'pass' for row in (c['current'] for c in diff['changes'] if c['status'] == 'resolved')))

    def test_coverage_drops_without_resolving_missing_pages_or_sample_dependent_issues(self):
        gone, fixed, kept, unchecked = (ROOT + path for path in ('gone', 'fixed', 'kept', 'unchecked'))
        previous = saved([page(gone, None, status=404), page(fixed, None, status=404), page(kept), page(unchecked)])
        current = saved([page(fixed), page(kept), page(unchecked, None, status=None, state='unavailable')], complete=False)
        diff = compare_site_audits(previous, current)
        self.assertTrue(diff['coverage']['previous']['coverage_complete'])
        self.assertFalse(diff['coverage']['current']['coverage_complete'])
        status = by_url(diff, 'HTTP.NOT_FOUND')
        self.assertEqual(status[gone]['status'], 'unchecked')
        self.assertEqual(status[gone]['current']['state'], 'absent')
        self.assertEqual(status[fixed]['status'], 'resolved')
        duplicates = by_url(diff, 'ONPAGE.TITLE_DUPLICATE')
        self.assertEqual(duplicates[unchecked]['status'], 'unchecked')
        current = saved([page(kept)], complete=False)
        change = by_url(compare_site_audits(previous, current), 'ONPAGE.TITLE_DUPLICATE')[kept]
        self.assertEqual(change['status'], 'unchecked')
        self.assertEqual(change['current'], {'state': 'not_measured', 'evidence': {'reason': 'comparison_coverage_limited'}})

    def test_link_entity_is_source_and_target_and_needs_its_own_current_pass(self):
        other, gone, regressed, unmeasured = (ROOT + path for path in ('other', 'gone', 'regressed', 'unmeasured'))
        previous = saved([page(), page(other), page(gone, None, status=404), page(regressed), page(unmeasured, None, status=404)],
                         edges=[(ROOT, gone), (ROOT, gone), (other, gone), (ROOT, regressed), (ROOT, unmeasured)])
        current = saved([page(), page(other), page(gone), page(regressed, None, status=404)], complete=False,
                        edges=[(ROOT, gone), (ROOT, regressed), (other, regressed), (ROOT, unmeasured)])
        diff = compare_site_audits(previous, current)
        rows = [row for row in diff['changes'] if row['rule_id'] == 'LINK.BROKEN_INTERNAL']
        self.assertEqual(len(rows), 5)
        self.assertEqual({(r['entity']['source_url'], r['entity']['target_url']): r['status'] for r in rows},
                         {(ROOT, gone): 'resolved', (other, gone): 'unchecked', (ROOT, regressed): 'new',
                          (other, regressed): 'unchecked', (ROOT, unmeasured): 'unchecked'})
        self.assertEqual(next(r for r in rows if r['entity']['target_url'] == unmeasured)['current']['evidence']['reason'],
                         'target_not_observed')
        saved_rule = next(rule for rule in previous['technical']['rules'] if rule['id'] == 'LINK.BROKEN_INTERNAL')
        self.assertEqual(len(saved_rule['findings']), 3)
        self.assertEqual(set(saved_rule['findings'][0]), {'url', 'evidence'})

    def test_sitemap_urls_and_external_samples_are_not_page_entities(self):
        sitemap, target, external = ROOT + 'sitemap.xml', ROOT + 'target', 'https://external.test/'
        broken = saved([page(target, None, status=404)], sitemaps=[{'url': sitemap, 'state': 'invalid_xml'}],
                       sitemap_urls=[target], outgoing=[page(external, None, status=410)])
        current = saved([page(target)], sitemaps=[{'url': sitemap, 'state': 'parsed'}])
        diff = compare_site_audits(broken, current)
        for rule, url, scope, status in (
            ('SITEMAP.INVALID_DOCUMENT', sitemap, 'SITEMAP', 'resolved'),
            ('SITEMAP.URL_HTTP_ERROR', target, 'SITEMAP_URL', 'unchecked'),
            ('LINK.BROKEN_EXTERNAL', external, 'EXTERNAL_URL', 'unchecked'),
            ('HTTP.NOT_FOUND', target, 'PAGE', 'resolved'),
        ):
            row = by_url(diff, rule)[url]
            self.assertEqual((row['scope'], row['status']), (scope, status))

    def test_compare_rejects_incompatible_runs(self):
        previous, current = saved([page(body=None, status=404)]), saved([page()])
        for field, value, expected in (
            ('scope', 'elsewhere.test', 'scope_mismatch'), ('max_pages', 8, 'crawl_config_mismatch'),
            ('max_external', 0, 'crawl_config_mismatch'), ('version', 2, 'rule_set_version_mismatch'),
            ('source', 'rendered', 'provenance_mismatch'),
        ):
            with self.subTest(field=field):
                other = deepcopy(current)
                (other['technical'] if field in {'source', 'version'} else other)[field] = value
                diff = compare_site_audits(previous, other)
                self.assertFalse(diff['comparable'])
                self.assertEqual(diff['reason'], expected)
                self.assertFalse(diff['changes'])
        self.assertEqual(compare_site_audits({}, current)['reason'], 'missing_technical_report')
        previous['technical']['version'] = current['technical']['version'] = 2
        self.assertEqual(compare_site_audits(previous, current)['reason'], 'unsupported_rule_set_version')

    def test_rule_version_mismatch_does_not_mask_compatible_rules(self):
        missing = ROOT + 'missing-title'
        previous = saved([page(body=None, status=404), page(missing, HTML.replace('<title>Title</title>', ''))])
        current = saved([page(), page(missing)])
        next(r for r in current['technical']['rules'] if r['id'] == 'HTTP.NOT_FOUND')['version'] = 2
        diff = compare_site_audits(previous, current)
        self.assertTrue(diff['comparable'])
        self.assertEqual(diff['incomparable_rules'], {'HTTP.NOT_FOUND': 'rule_version_mismatch'})
        self.assertFalse(by_url(diff, 'HTTP.NOT_FOUND'))
        self.assertEqual(by_url(diff, 'ONPAGE.TITLE_MISSING')[missing]['status'], 'resolved')
