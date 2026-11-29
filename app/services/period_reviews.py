"""Read bounded, authorized local sources without materializing snapshots or locks."""
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
import sqlite3
from typing import Any

from app.auth.resource_access import ResourceActor
from app.domain import common_analysis, period_review as domain
from app.domain.path_safety import is_reparse_point
from app.domain.temporal_memory import diff, snapshot
from app.repositories import runs, saved_analyses, temporal_memory, temporal_sources
from app.services import paper_bank, topic_dashboard, topic_profiles, workbench


def sources(topic: str, actor: ResourceActor) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[Path, Any]]:
    signatures = temporal_sources._manifests()
    signatures[topic_profiles.PROFILE_LIBRARY_PATH] = temporal_sources._signature(topic_profiles.PROFILE_LIBRARY_PATH)
    profile = paper_bank._load_topic_profile(topic, actor=actor)
    records = topic_dashboard._topic_run_records(str(profile.get('topic') or ''), profile_id=topic, actor=actor)
    if len(records) > 1000:
        raise ValueError('period_review_source_limit')
    for run in records:
        paths = runs.build_run_paths(str(run['run_id']))
        loaded = runs.load_run_record(str(run['run_id']))
        path = Path(loaded.get('artifacts', {}).get('triage_jsonl') or paths.triage_dir / 'triage.jsonl')
        if (not path.resolve().is_relative_to(paths.run_dir.resolve())
                or not paths.run_dir.resolve().is_relative_to(runs.STORAGE_ROOT.resolve())
                or is_reparse_point(paths.run_dir)):
            raise ValueError('period_review_source_unavailable')
        signatures[path] = temporal_sources._signature(path)
    discoveries: list[tuple[dict[str, Any], dict[str, Any]]] = []
    missing = []
    for run in records:
        try:
            discoveries.extend((run, raw) for raw in workbench.load_run_triage_items(str(run['run_id'])))
        except FileNotFoundError:
            missing.append(str(run['run_id']))
    if missing:
        raise ValueError('period_review_source_unavailable')
    catalog = paper_bank._project_catalog(discoveries, [], review_unavailable=True, collection_membership={})
    if len(catalog) > 10_000:
        raise ValueError('period_review_source_limit')
    return catalog, records, signatures


def unchanged(signatures: dict[Path, Any]) -> bool:
    current = temporal_sources._manifests()
    if any(path not in signatures for path in current):
        return False
    return all(temporal_sources._signature(path) == signature for path, signature in signatures.items())


def capture(c: sqlite3.Connection, topic: str, actor: ResourceActor, query: domain.Query,
            reference: dict[str, Any] | None = None) -> dict[str, Any]:
    catalog, records, signatures = sources(topic, actor)
    filtered = [v for v in catalog if (not query.providers or v['sourceProvider'] in query.providers)
                and (not query.query or paper_bank._matches_query(v, query.query))]
    queries = []
    for run in records:
        raw_request = run.get('request')
        request: dict[str, Any] = raw_request if isinstance(raw_request, dict) else {}
        recorded = run.get('queries', request.get('queries'))
        if recorded is None and isinstance(request.get('query'), str):
            recorded = [request['query']]
        queries.append(dict(run_id=run['run_id'], queries=deepcopy(recorded) if isinstance(recorded, list)
                            and all(isinstance(x, str) for x in recorded) else None,
                            source_provider=request.get('source_provider') if isinstance(request.get('source_provider'), str) else None))
    by_scope = {domain.digest([row['queries'], row['source_provider']]): dict(queries=row['queries'], source_provider=row['source_provider'])
                for row in queries if row['queries'] is not None}
    search_scopes = [by_scope[key] for key in sorted(by_scope)]
    scope = dict(query=query.query, providers=query.providers, search_runs=queries, search_scopes=search_scopes,
                 search_scope_state='RECORDED' if queries and all(row['queries'] is not None and row['source_provider'] for row in queries) else 'UNKNOWN',
                 date_basis='PUBLISHED_ONLY', denominator_rule='CANONICAL_PAPER_IN_FROZEN_LOCAL_FILTER_V1',
                 classification_version='NOT_USED', formula_version=domain.FORMULA,
                 filtered_out_papers=len({x['canonicalPaperId'] for x in catalog} - {x['canonicalPaperId'] for x in filtered}))
    papers = [dict(canonical_paper_id=v['canonicalPaperId'], paper_version_id=v['paperVersionId'],
                   title=v['title'], metadata_digest=v['metadataDigest'], source_identity=v['sourceIdentity'],
                   publication=domain.publication(v['_raw'].get('published')),
                   occurrences=deepcopy(v['compatibility']['occurrences'])) for v in filtered]
    analyses = []
    for identity in query.analysis_ids:
        archive = saved_analyses._get(c, topic, identity, actor.subject)
        # Both current archive formats preserve claims/qualification captures,
        # not a server-held Paper Bank occurrence binding. Never join by text ID.
        analyses.append(dict(analysis_id=identity, saved_at=archive['saved_at'],
            input_origin=archive['receipt']['input_origin'], bundle_digest=saved_analyses.digest(archive['bundle']),
            receipt=deepcopy(archive['receipt']), decision=deepcopy(archive['latest_decision']),
            common=common_analysis.project(archive['receipt']['draft']),
            link=dict(state='UNLINKED', reason='NO_SERVER_HELD_PAPER_BANK_BINDING')))
    library: dict[str, Any] = dict(state='NOT_SELECTED', before=None, after=None, added=None, removed=None)
    snapshots = []
    if query.from_snapshot_id and query.to_snapshot_id:
        if not temporal_memory._exists(c):
            raise KeyError('period_review_snapshot_not_found')
        before, after = (temporal_memory._load(c, identity) for identity in (query.from_snapshot_id, query.to_snapshot_id))
        if before.topic_id != topic or after.topic_id != topic:
            raise KeyError('period_review_snapshot_not_found')
        from datetime import datetime
        for item in (before, after):
            rebuilt = snapshot(topic, item.members, item.created_at, item.parent_snapshot_id)
            if asdict(rebuilt) != asdict(item) or datetime.fromisoformat(item.created_at).utcoffset() is None:
                raise ValueError('period_review_source_unavailable')
        if datetime.fromisoformat(before.created_at) > datetime.fromisoformat(after.created_at):
            raise ValueError('period_review_snapshot_order')
        events = diff(before, after)
        snapshots = [asdict(before), asdict(after)]
        library = dict(state='OBSERVED_PAIR', before=before.snapshot_id, after=after.snapshot_id,
                       observed_from=before.created_at, observed_to=after.created_at,
                       added=sum(e.event_type == 'PAPER_ADDED' for e in events),
                       removed=sum(e.event_type == 'PAPER_REMOVED' for e in events),
                       events=[asdict(e) for e in events], scope='WHOLE_TOPIC_SNAPSHOTS', search_scope_state='UNKNOWN')
    inputs = dict(schema_version=domain.SCHEMA, topic_id=topic, query=query.model_dump(), scope=scope,
                  papers=papers, analyses=analyses, snapshots=snapshots, library_change=library,
                  comparability=domain.comparable(scope, reference['inputs'] if reference else None),
                  reference_scope=deepcopy(reference['inputs']['scope']) if reference else None,
                  reference_digest=domain.digest(reference) if reference else None)
    if len(domain.preserved_json(inputs).encode('utf-8')) > domain.MAX_INPUT_BYTES:
        raise ValueError('period_review_source_limit')
    if not unchanged(signatures):
        raise ValueError('period_review_source_changed')
    return inputs
