"""Black-box Compose smoke; never sends a paid provider request."""
import json
import os
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


base = os.getenv('SMOKE_URL', 'http://127.0.0.1:3000') + '/api/v1'


def request(path, body=None):
    req = Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers={'Content-Type': 'application/json'})
    with urlopen(req, timeout=10) as result:
        data = result.read()
        return json.loads(data) if result.headers.get_content_type() == 'application/json' else data


def main():
    assert request('/health') == {'status': 'ok'}
    assert request('/integrations')['google_competitor_reason']
    catalog = request('/backlinks/data-sources')
    assert catalog['catalogue'] == 'https://index.commoncrawl.org/graphinfo.json'
    if not catalog['published_levels']:
        overview = request('/backlinks/overview?domain=edumaia.ru')
        assert overview['status'] == 'not_imported' and overview['snapshot'] is None and 'authority' not in overview
        assert request('/backlinks/referring-domains?domain=edumaia.ru')['items'] == []
    assert request('/backlinks/verified?domain=edumaia.ru')['granularity'] == 'url'
    google = request('/projects', {'domain': 'edumaia.ru', 'engine': 'google', 'keywords': ['егэ математика профиль']})
    google_estimate = request(f"/projects/{google['id']}/estimate")
    assert not google_estimate['live_available'] and google_estimate['live_requests'] is None
    project = request('/projects', {'domain': 'edumaia.ru', 'engine': 'yandex', 'device': 'mobile', 'region': '213'})
    path = f"/projects/{project['id']}"
    project = request(path + '/keywords/import', {'keywords': ['егэ математика профиль', 'ЕГЭ математика профиль', 'решение задач егэ по математике', 'уникальная незнакомая фраза']})
    assert len(project['keywords']) == 3
    estimate = request(path + '/estimate')
    assert (estimate['demo_requests'], estimate['live_requests'], estimate['depth']) == (0, 3, 10)
    try:
        request(path + '/jobs', {'token': str(uuid4()), 'mode': 'live', 'approved': False})
        raise AssertionError('Unapproved live job was accepted')
    except HTTPError as exc:
        assert exc.code == 409
    payload = {'mode': 'demo', 'token': str(uuid4())}
    job = request(path + '/jobs', payload)
    assert request(path + '/jobs', payload)['id'] == job['id']
    for _ in range(40):
        job = request(f"/jobs/{job['id']}")
        if job['status'] == 'done':
            break
        assert job['status'] in ('queued', 'running'), job
        time.sleep(.25)
    assert job['status'] == 'done' and job['completed'] == 3
    result = request(path + '/report?mode=demo')
    assert (result['covered'], result['top10'], result['project']['region']) == (2, 1, '213')
    assert [row['state'] for row in result['rows']] == ['ranked', 'outside_top_10', 'error']
    assert result['source'] == 'demo'
    live = request(path + '/report?mode=live')
    assert live['covered'] == 0 and live['source'] == 'public_search_api_yandex'
    archive = request(path + '/report?mode=archive')
    assert archive['covered'] == 0 and archive['source'] == 'legacy_xmlriver'
    assert request(path + '/jobs?mode=demo')[0]['id'] == job['id']
    assert request(path + '/report?job_id=' + job['id'])['rows'] == result['rows']
    assert b'edumaia.ru,yandex,213,mobile,demo' in request(path + '/export')
    bad_origin = Request(base + '/projects', data=b'{}', headers={'Content-Type': 'application/json', 'Origin': 'https://example.com'})
    try:
        urlopen(bad_origin, timeout=10)
        raise AssertionError('Cross-origin write accepted')
    except HTTPError as exc:
        assert exc.code == 403
    print(f"Compose E2E: 3 terms, 2 fixture snapshots, 1 coverage error, 0 paid calls; project {project['id']}")


if __name__ == '__main__':
    main()
