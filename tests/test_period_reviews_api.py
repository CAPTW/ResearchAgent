from contextlib import closing
import sqlite3

import pytest

from app.api import period_reviews as api
from app.auth.resource_access import ResourceActor
from app.db.bootstrap import connect_metadata_index
from app.repositories import period_reviews as repo
from tests import test_saved_analyses_api as existing
from tests.test_saved_analyses import bundle

@pytest.fixture
def http(seeded, monkeypatch):
    # Isolate GET mutation assertions from independent scheduler heartbeats.
    monkeypatch.setenv('TOPIC_SCHEDULER_MODE', 'external')
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.auth.security import require_product_user
    app = create_app()
    app.dependency_overrides[require_product_user] = lambda: None
    with TestClient(app) as client:
        yield client

seeded = existing.seeded


def test_preview_preserve_export_no_automatic_writes_and_actor_isolation(http, seeded, monkeypatch):
    root = f'/api/topics/{seeded.TOPIC_A_ID}/period-reviews'
    with closing(connect_metadata_index(read_only=True)) as c:
        before = list(c.iterdump())
    assert http.get(root).json()['items'] == []
    preview = http.get(root + '/preview', params=dict(start_month='2025-01', end_month='2027-01'))
    assert preview.status_code == 200, preview.text
    assert preview.headers['cache-control'] == 'no-store'
    with closing(connect_metadata_index(read_only=True)) as c:
        assert list(c.iterdump()) == before and not repo._exists(c)
    p = preview.json()
    body = dict(request_id='save', query=p['inputs']['query'], expected_input_digest=p['input_digest'])
    saved = http.post(root, json=body)
    assert saved.status_code == 200, saved.text
    value = saved.json()
    url = root + '/' + value['review_id']
    assert http.post(root, json=body).json() == value
    assert http.get(root).json()['total'] == 1
    assert http.get(url).json() == value
    assert http.get(url + '/export?format=json').json() == value
    assert http.get(url + '/export?format=markdown').text == value['markdown']
    assert http.get(url + '/export?format=csv').status_code == 422
    monkeypatch.setattr(api, 'resource_actor_for_user', lambda _: ResourceActor.oidc_user('other-admin', is_admin=True))
    assert http.get(root).status_code == 404
    from app.services import topic_profiles
    monkeypatch.setattr(topic_profiles, 'SYSTEM_TEMPLATE_PROFILE_IDS', topic_profiles.SYSTEM_TEMPLATE_PROFILE_IDS | {seeded.TOPIC_A_ID})
    assert http.get(root).json()['items'] == []
    for target in [url, url + '/export?format=json', url.replace(seeded.TOPIC_A_ID, seeded.TOPIC_B_ID)]:
        assert http.get(target).status_code == 404
    assert http.get(root + '/preview', params=dict(start_month='2025-01', end_month='2027-01', reference_id=value['review_id'])).status_code == 404


@pytest.mark.parametrize('params', [
    dict(start_month='2026-13', end_month='2027-01'), dict(start_month='2026-02', end_month='2026-02'),
    dict(start_month='2026-01', end_month='2027-01', from_snapshot_id='missing'),
    dict(start_month='0000-01', end_month='2027-01'),
])
def test_invalid_query_does_not_initialize_extension(http, seeded, params):
    root = f'/api/topics/{seeded.TOPIC_A_ID}/period-reviews'
    assert http.get(root + '/preview', params=params).status_code == 422
    with closing(connect_metadata_index(read_only=True)) as c:
        assert not repo._exists(c)


def test_unreviewed_import_and_changed_decision_cannot_be_silently_preserved(http, seeded):
    analyses = f'/api/topics/{seeded.TOPIC_A_ID}/saved-analyses'
    archive = http.post(analyses, json=bundle()).json()
    root = f'/api/topics/{seeded.TOPIC_A_ID}/period-reviews'
    params = dict(start_month='2025-01', end_month='2027-01', analysis_ids=[archive['analysis_id']])
    p = http.get(root + '/preview', params=params).json()
    assert not p['can_preserve'] and p['summary']['unlinked_analyses'] == 1
    body = dict(request_id='one', query=p['inputs']['query'], expected_input_digest=p['input_digest'])
    assert http.post(root, json=body).status_code == 409
    assert http.get(root).json()['total'] == 0
    assert http.post(root, json={**body, 'owner_id': 'forged'}).status_code == 422
    response = http.post(analyses + '/' + archive['analysis_id'] + '/decisions', json=dict(request_id='review', expected_previous_id=None, state='reviewed', note='read'))
    assert response.status_code == 200
    assert http.post(root, json=body).json()['detail'] == 'period_review_source_changed'


def test_source_failure_is_unavailable_not_empty_or_private_error(http, seeded, monkeypatch):
    def broken(*args):
        raise sqlite3.OperationalError('private path and credentials')
    monkeypatch.setattr(repo, 'listing', broken)
    result = http.get(f'/api/topics/{seeded.TOPIC_A_ID}/period-reviews')
    assert result.status_code == 503 and result.json() == {'detail': 'period_review_unavailable'}
