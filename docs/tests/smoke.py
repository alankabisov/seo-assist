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
    integrations = request('/integrations')
    assert integrations['google_competitor_reason']
    assert integrations['wordstat']['daily_request_cap'] >= 0
    assert integrations['wordstat']['batch_limit'] == 10
    for route, body in (('/wordstat', {'phrase': 'теннис', 'report': 'phrases'}),
                        ('/wordstat/batch', {'phrases': ['теннис', 'сквош'], 'max_requests': 2})):
        try:
            request(route, {**body, 'token': str(uuid4())})
            raise AssertionError('Unapproved Wordstat request was accepted')
        except HTTPError as exc:
            assert exc.code == 409
    assert request('/search-regions?q=213')[0] == {'id': '213', 'name': 'Москва'}
    domain = 'smoke.seo-assist.example'
    google = request('/projects', {'domain': domain, 'engine': 'google', 'keywords': ['егэ математика профиль']})
    google_estimate = request(f"/projects/{google['id']}/estimate")
    assert not google_estimate['live_available'] and google_estimate['live_requests'] is None
    profile = {'domain': domain, 'engine': 'yandex', 'device': 'mobile', 'region': '213'}
    project = request('/projects', profile)
    assert request('/projects', profile)['id'] == project['id']
    path = f"/projects/{project['id']}"
    assert request(path + '/links/capabilities')['usage']['monthly_limit'] >= 0
    assert request(path + '/links/report?report=referring_domains')['status'] == 'not_fetched'
    assert 'items' in request(path + '/links/monitors')
    try:
        request(path + '/links/refresh', {'report': 'summary', 'token': str(uuid4()), 'max_credits': 0, 'approved': False})
        raise AssertionError('Unapproved link report was accepted')
    except HTTPError as exc:
        assert exc.code == 409
    project = request(path + '/keywords/import', {'keywords': ['егэ математика профиль', 'ЕГЭ математика профиль', 'решение задач егэ по математике', 'уникальная незнакомая фраза']})
    assert len(project['keywords']) == 3
    estimate = request(path + '/estimate')
    assert (estimate['demo_requests'], estimate['live_requests'], estimate['depth']) == (0, 3, 100)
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
    assert (result['covered'], result['top10'], result['project']['region']) == (2, 0, '213')
    assert [row['state'] for row in result['rows']] == ['outside_top_10', 'outside_top_10', 'error']
    assert result['source'] == 'demo'
    live = request(path + '/report?mode=live')
    assert live['covered'] == 0 and live['source'] == 'public_search_api_yandex'
    archive = request(path + '/report?mode=archive')
    assert archive['covered'] == 0 and archive['source'] == 'legacy_xmlriver'
    assert request(path + '/jobs?mode=demo')[0]['id'] == job['id']
    assert request(path + '/report')['source'] == 'public_search_api_yandex'
    assert request(path + '/jobs') == []
    assert request(path + '/report?mode=demo&job_id=' + job['id'])['rows'] == result['rows']
    assert f'{domain},yandex,213,mobile,demo'.encode() in request(path + '/export?mode=demo')
    bad_origin = Request(base + '/projects', data=b'{}', headers={'Content-Type': 'application/json', 'Origin': 'https://example.com'})
    try:
        urlopen(bad_origin, timeout=10)
        raise AssertionError('Cross-origin write accepted')
    except HTTPError as exc:
        assert exc.code == 403
    print(f"Compose E2E: 3 terms, 2 fixture snapshots, 1 coverage error, 0 paid calls; project {project['id']}")


if __name__ == '__main__':
    main()
