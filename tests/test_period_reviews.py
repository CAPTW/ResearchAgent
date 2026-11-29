from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import subprocess
import sys

import pytest

from app.auth.resource_access import local_resource_actor
from app.db.bootstrap import connect_metadata_index
from app.domain import period_review as domain
from app.domain.temporal_memory import Member
from app.repositories import period_reviews as repo, saved_analyses, temporal_memory
from app.services import period_reviews as sources
from app.domain.saved_analysis import Decision
from tests.test_saved_analyses import bundle
from tests import test_temporal_memory

seeded = test_temporal_memory.seeded


def query(**patch):
    return domain.Query(start_month='2025-01', end_month='2027-01', **patch)


def command(preview, request='one'):
    return domain.Create(request_id=request, expected_input_digest=preview['input_digest'], query=preview['inputs']['query'])


def state():
    with closing(connect_metadata_index(read_only=True)) as c:
        return list(c.iterdump())


@pytest.mark.parametrize(('raw', 'state', 'month'), [
    (None, 'MISSING', None), (' ', 'MISSING', None), (0, 'INVALID', None),
    ('2026-02-30', 'INVALID', None), ('2026-13', 'INVALID', None), ('0000-01', 'INVALID', None),
    ('2026-01-garbage', 'INVALID', None), ('2026-01-01junk', 'INVALID', None),
    ('2024-02-29', 'KNOWN', '2024-02'), ('2026-01', 'KNOWN', '2026-01'),
    ('2026-01-01T00:30:00+09:00', 'KNOWN', '2026-01'),
])
def test_publication_uses_only_valid_original_calendar_month(raw, state, month):
    value = domain.publication(raw)
    assert value['state'] == state and value['month'] == month and value['recorded'] == raw


def test_deduplicated_denominators_missing_invalid_and_exclusive_boundary():
    inputs = dict(query=dict(start_month='2026-01', end_month='2026-03'),
        papers=[dict(canonical_paper_id=work, publication=domain.publication(date)) for work, date in [
            ('a', '2026-01'), ('a', '2026-02'), ('b', '2026-03'), ('c', None), ('d', '2026-02-30'), ('e', '2026-02-28')]],
        analyses=[], scope=dict(filtered_out_papers=2), library_change={}, comparability={})
    value = domain.summarize(inputs)
    assert (value['scope_papers'], value['scope_versions'], value['period_papers']) == (5, 6, 2)
    assert value['publication_months'] == [{'month': '2026-01', 'papers': 1}, {'month': '2026-02', 'papers': 1}]
    assert value['unknown_date_papers'] == 2 and value['outside_period_papers'] == 1
    assert value['invalid_date_versions'] == 1 and value['filtered_out_papers'] == 2
    assert value['analysis_coverage']['numerator'] is None and value['analysis_coverage']['denominator'] == 2
    inputs['papers'] = []
    assert domain.summarize(inputs)['analysis_coverage']['state'] == 'INSUFFICIENT_DENOMINATOR'


@pytest.mark.parametrize('field', ['query', 'providers', 'date_basis', 'denominator_rule', 'classification_version', 'formula_version'])
def test_scope_and_formula_changes_never_merge_series(field):
    scope = dict(query='', providers=[], date_basis='PUBLISHED_ONLY', denominator_rule='papers',
                 classification_version='NOT_USED', formula_version='one', search_scope_state='RECORDED', search_scopes=['recorded'])
    assert domain.comparable(scope, {'scope': scope})['state'] == 'CONDITIONS_MATCH'
    other = {**scope, field: 'different'}
    assert field in domain.comparable(scope, {'scope': other})['reasons']
    assert domain.comparable({**scope, 'search_scope_state': 'UNKNOWN'}, {'scope': scope})['state'] == 'CONDITIONS_DIFFER'


def test_read_only_preview_no_schema_writes_no_updated_date_fallback(seeded):
    actor = local_resource_actor()
    before = state()
    value = repo.preview(seeded.TOPIC_A_ID, actor, query())
    assert state() == before
    assert value['summary']['scope_versions'] > value['summary']['scope_papers']
    assert value['inputs']['scope']['date_basis'] == 'PUBLISHED_ONLY'
    assert value['summary']['library_change']['state'] == 'NOT_SELECTED'
    for row in value['inputs']['papers']:
        assert row['publication']['state'] in {'KNOWN', 'MISSING', 'INVALID'}
    with closing(connect_metadata_index(read_only=True)) as c:
        assert not repo._exists(c)


def test_unlinked_import_needs_current_human_review_and_preserves_unicode(seeded):
    actor = local_resource_actor()
    topic = seeded.TOPIC_A_ID
    archive = saved_analyses.save(topic, actor.subject, bundle())
    q = query(analysis_ids=[archive['analysis_id'], archive['analysis_id']])
    preview = repo.preview(topic, actor, q)
    assert not preview['can_preserve'] and preview['summary']['selected_analyses'] == 1
    assert preview['summary']['unlinked_analyses'] == 1
    before = state()
    with pytest.raises(ValueError, match='analysis_not_reviewed'):
        repo.create(topic, actor, command(preview))
    assert state() == before
    note = '정확한 e\u0301 메모'
    saved_analyses.decide(topic, archive['analysis_id'], actor.subject,
                         Decision(request_id='review', expected_previous_id=None, state='reviewed', note=note))
    with pytest.raises(ValueError, match='source_changed'):
        repo.create(topic, actor, command(preview))
    preview = repo.preview(topic, actor, q)
    value = repo.create(topic, actor, command(preview))
    before = state()
    assert value['inputs']['analyses'][0]['decision']['note'] == note
    assert value['inputs']['analyses'][0]['receipt'] == archive['receipt']
    assert note in repo.export(topic, actor.subject, value['review_id'], 'markdown')
    assert json.loads(repo.export(topic, actor.subject, value['review_id'], 'json')) == value
    assert state() == before


def test_replay_concurrency_rollback_and_reopen_exact_history(seeded, monkeypatch):
    actor = local_resource_actor()
    topic = seeded.TOPIC_A_ID
    preview = repo.preview(topic, actor, query())
    body = command(preview)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: repo.create(topic, actor, body), range(6)))
    assert all(r == results[0] for r in results)
    value = results[0]
    assert repo.listing(topic, actor.subject)['total'] == 1
    with pytest.raises(ValueError, match='request_conflict'):
        repo.create(topic, actor, body.model_copy(update={'expected_input_digest': '0' * 64}))
    before = state()
    for phase in ('before_insert', 'after_insert'):
        def crash(at):
            if at == phase:
                raise RuntimeError('injected')
        monkeypatch.setattr(repo, 'checkpoint', crash)
        with pytest.raises(RuntimeError, match='injected'):
            repo.create(topic, actor, command(preview, 'rollback-' + phase))
        assert state() == before
    monkeypatch.setattr(sources, 'sources', lambda *args: (_ for _ in ()).throw(AssertionError('must use frozen records')))
    assert repo.detail(topic, actor.subject, value['review_id']) == value
    assert repo.create(topic, actor, body) == value
    with closing(connect_metadata_index()) as c:
        for sql in ('UPDATE period_reviews SET owner_id=owner_id', 'DELETE FROM period_reviews'):
            with pytest.raises(Exception, match='immutable'):
                c.execute(sql)


def test_source_change_during_read_is_not_preserved(seeded, monkeypatch):
    actor = local_resource_actor()
    before = state()
    monkeypatch.setattr(sources, 'unchanged', lambda _: False)
    with pytest.raises(ValueError, match='source_changed'):
        repo.preview(seeded.TOPIC_A_ID, actor, query())
    assert state() == before


def test_snapshot_pair_keeps_actual_observation_times_and_distinct_denominator(seeded):
    actor = local_resource_actor()
    topic = seeded.TOPIC_A_ID
    first, _ = temporal_memory.capture(topic, lambda _: [Member('one', 'v1')])
    second, _ = temporal_memory.capture(topic, lambda _: [Member('one', 'v2'), Member('two', 'v3')])
    preview = repo.preview(topic, actor, query(from_snapshot_id=first.snapshot_id, to_snapshot_id=second.snapshot_id))
    change = preview['summary']['library_change']
    assert change['added'] == 1 and change['removed'] == 0
    assert change['observed_from'] == first.created_at and change['observed_to'] == second.created_at
    assert change['scope'] == 'WHOLE_TOPIC_SNAPSHOTS' and change['search_scope_state'] == 'UNKNOWN'
    with pytest.raises(ValueError, match='snapshot_order'):
        repo.preview(topic, actor, query(from_snapshot_id=second.snapshot_id, to_snapshot_id=first.snapshot_id))


def test_process_death_rolls_back_and_fresh_process_reopens(seeded, tmp_path):
    actor = local_resource_actor()
    topic = seeded.TOPIC_A_ID
    preview = repo.preview(topic, actor, query())
    value = repo.create(topic, actor, command(preview))
    body_file = tmp_path / 'body.json'
    body_file.write_text(domain.preserved_json(command(preview, 'die').model_dump()), encoding='utf-8')
    script = tmp_path / 'crash.py'
    script.write_text('''import json,os,sys
from pathlib import Path
from app.auth.resource_access import local_resource_actor
from app.domain.period_review import Create
from app.repositories import period_reviews as r
def crash(phase):
    if phase=='after_insert': os._exit(78)
r.checkpoint=crash
r.create(sys.argv[1],local_resource_actor(),Create.model_validate(json.loads(Path(sys.argv[2]).read_text(encoding='utf-8'))))
''', encoding='utf-8')
    done = subprocess.run([sys.executable, '-B', str(script), topic, str(body_file)], capture_output=True, timeout=30)
    assert done.returncode == 78, done.stderr.decode('utf-8', 'replace')
    assert repo.listing(topic, actor.subject)['total'] == 1
    script2 = tmp_path / 'reopen.py'
    script2.write_text('''import sys
from app.auth.resource_access import local_resource_actor
from app.repositories.period_reviews import export
sys.stdout.buffer.write(export(sys.argv[1],local_resource_actor().subject,sys.argv[2],'json').encode('utf-8'))
''', encoding='utf-8')
    opened = subprocess.run([sys.executable, '-B', str(script2), topic, value['review_id']], capture_output=True, timeout=30)
    assert opened.returncode == 0, opened.stderr.decode('utf-8', 'replace')
    assert opened.stdout == domain.preserved_json(value).encode('utf-8')


def test_frozen_record_survives_source_metadata_and_policy_changes(seeded, monkeypatch):
    actor = local_resource_actor()
    topic = seeded.TOPIC_A_ID
    original = repo.preview(topic, actor, query())
    stored = repo.create(topic, actor, command(original))
    before_json = repo.export(topic, actor.subject, stored['review_id'], 'json')
    before_md = repo.export(topic, actor.subject, stored['review_id'], 'markdown')
    catalog, records, signatures = sources.sources(topic, actor)
    for row in catalog:
        row['_raw']['published'] = '2099-01'
    monkeypatch.setattr(sources, 'sources', lambda *args: (catalog, records, signatures))
    changed = repo.preview(topic, actor, query(reference_id=stored['review_id']))
    assert changed['summary']['period_papers'] == 0
    assert changed['summary']['comparability']['state'] == 'CONDITIONS_DIFFER'
    assert repo.export(topic, actor.subject, stored['review_id'], 'json') == before_json
    assert repo.export(topic, actor.subject, stored['review_id'], 'markdown') == before_md
    empty = repo.preview(topic, actor, query(providers=['no-such-provider']))
    assert empty['summary']['scope_papers'] == 0
    assert empty['summary']['filtered_out_papers'] == original['summary']['scope_papers']
    assert empty['summary']['analysis_coverage']['state'] == 'INSUFFICIENT_DENOMINATOR'


def test_inconsistent_stored_payload_fails_closed(seeded):
    actor = local_resource_actor()
    value = repo.create(seeded.TOPIC_A_ID, actor, command(repo.preview(seeded.TOPIC_A_ID, actor, query())))
    # Only the disposable test DB is deliberately corrupted.
    with closing(connect_metadata_index()) as c, c:
        c.execute('DROP TRIGGER period_reviews_no_update')
        c.execute("UPDATE period_reviews SET payload_json='{}'")
    with pytest.raises(ValueError, match='integrity_invalid'):
        repo.detail(seeded.TOPIC_A_ID, actor.subject, value['review_id'])
