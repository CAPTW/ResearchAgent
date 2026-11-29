from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path

import pytest

from app.domain import common_analysis as domain
from app.db.bootstrap import connect_metadata_index
from app.auth.resource_access import ResourceActor
from app.api import saved_analyses as api
from tests import test_saved_analyses_api as existing
from tests.test_saved_analyses import bundle

http = existing.http
seeded = existing.seeded
CASES = json.loads((Path(__file__).parent / 'fixtures/common_analysis.json').read_text(encoding='utf-8'))


@pytest.mark.parametrize('case', CASES, ids=lambda x: x['name'])
def test_shared_field_semantics_without_mutation(case):
    before = deepcopy(case['input'])
    result = domain.field(case['input'])
    assert result['state'] == case['state'] and result['value'] == case['value']
    assert case['input'] == before
    if result['scope'] is not None:
        assert result['scope'] == case['input']['scope']
        assert result['origin'] == case['input']['origin']
    else:
        assert result['origin'] == 'MODEL_INTERPRETATION'


def test_fields_do_not_require_experimental_paper_or_invent_missing_questions():
    for paper_type in ('theory', 'review', 'qualitative', 'system', 'experimental'):
        result = domain.project({'paper_type': paper_type, 'method_summary': 'preserved e\u0301'})
        fields = {f['key']: f for f in result['fields']}
        assert fields['paper_type']['value'] == paper_type
        assert fields['research_question']['state'] == 'UNRECORDED'
        assert fields['conditions']['state'] == 'UNRECORDED'
        assert fields['method_summary']['value'] == 'preserved e\u0301'


def test_common_analysis_fixture_has_no_independent_scheduler_writer(http):
    worker = http.app.state.topic_schedule_worker
    assert not worker.enabled and worker._thread is None


def test_common_api_keeps_raw_archive_and_database_unchanged_and_owner_private(http, seeded, monkeypatch):
    root = f'/api/topics/{seeded.TOPIC_A_ID}/saved-analyses'
    archive = http.post(root, json=bundle()).json()
    url = root + '/' + archive['analysis_id']
    with closing(connect_metadata_index(read_only=True)) as c:
        before = list(c.iterdump())
    response = http.get(url + '/common')
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert response.json() == domain.archive_view(archive)
    assert http.get(url).json() == archive
    with closing(connect_metadata_index(read_only=True)) as c:
        assert list(c.iterdump()) == before
    monkeypatch.setattr(api, 'resource_actor_for_user', lambda _: ResourceActor.oidc_user('other', is_admin=True))
    assert http.get(url + '/common').status_code == 404
    assert http.get(url.replace(seeded.TOPIC_A_ID, seeded.TOPIC_B_ID) + '/common').status_code == 404
