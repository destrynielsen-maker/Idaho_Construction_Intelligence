"""Write and independently replay a synthetic Permit Progress checkpoint."""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import gettempdir

from idaho_permits.progress import PermitProgress


SOURCE = 'SYNTHETIC hosted Permit Progress proof'
SOURCE_URL = 'https://permit-history.example/building/SYNTHETIC-001'
KEY = 'ZZ:SYNTHETIC PERMIT JURISDICTION:SYNTHETIC-001'
FIRST = '2026-02-10T18:00:00+00:00'
CHANGED = '2026-02-11T18:00:00+00:00'
LATER = '2026-02-12T18:00:00+00:00'
ISSUE_DATE = '2026-02-11'
RECEIVED_DATE = '2026-02-09'
EVENT_ID = '536e4a68a6a2103ac012dc1959e3edf69ec48998ef5601d679bed2c3d1934778'
ISSUE_EVIDENCE = {'BP_ReceivedDate': RECEIVED_DATE, 'PemitIssued': 'Permit Issued', 'PermitIssuedDate': ISSUE_DATE}
EXPECTED_CHANGE = {
    'event_id': EVENT_ID, 'field': 'stage', 'previous_value': 'application_under_review', 'new_value': 'issued',
    'observed_at': CHANGED, 'event_date': ISSUE_DATE, 'source_url': SOURCE_URL, 'source_name': SOURCE,
    'source_status': 'SYNTHETIC permit issued', 'source_evidence': ISSUE_EVIDENCE, 'verified': True,
}
LEDGER = 'ledger.json'
MANIFEST = 'manifest.json'


def require(condition, failure):
    if not condition:
        raise ValueError(failure)


def temporary_path(value):
    path = value.resolve()
    temp = Path(os.environ.get('RUNNER_TEMP') or gettempdir()).resolve()
    require(path != temp and path.is_relative_to(temp), 'Proof paths must be beneath the runner temporary directory')
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def observe(ledger, at, *, issued):
    row = {
        'state': 'ZZ', 'issuer': 'SYNTHETIC Permit Jurisdiction', 'permit_id': 'SYNTHETIC-001',
        'record_kind': 'building_permit', 'stage': 'issued' if issued else 'application_under_review',
        'issued_flag': True if issued else None, 'issue_date': ISSUE_DATE if issued else None,
        'received_date': RECEIVED_DATE, 'source_url': SOURCE_URL, 'source_disposition': 'active',
        'source_status': 'SYNTHETIC permit issued' if issued else 'SYNTHETIC permit in review',
        'inspection_status': 'unknown', 'progress_evidence_version': 'synthetic-hosted-proof-v1',
        'source_evidence': ISSUE_EVIDENCE if issued else {'BP_ReceivedDate': RECEIVED_DATE},
    }
    ledger.observe(SOURCE, SOURCE_URL, [row], at, complete=True, coverage_start=RECEIVED_DATE,
                   coverage_end=at[:10], latest_official_record_date=ISSUE_DATE if issued else RECEIVED_DATE)


def check_history(ledger, through):
    require(set(ledger.permits) == {KEY} and len(ledger.sources) == 1, 'Synthetic ledger identity changed')
    row = ledger.permits[KEY]
    require(row['changes'] == [EXPECTED_CHANGE], 'Expected the same single verified stage transition')
    require(row['first_observed_at'] == FIRST and row['last_observed_at'] == through,
            'First or last observed timestamp is incorrect')
    require(row['issued_flag'] is True and row['issue_date'] == ISSUE_DATE and row['stage'] == 'issued',
            'Issued evidence was not retained')
    source = next(iter(ledger.sources.values()))
    require(source['last_successful_refresh'] == through and source['latest_official_record_date'] == ISSUE_DATE,
            'Successful source observation was not retained')


def save(ledger, directory):
    directory.mkdir(parents=True, exist_ok=False)
    canonical, mirror = directory / LEDGER, directory / 'mirror.json'
    ledger.save(canonical, mirror)
    require(canonical.read_bytes() == mirror.read_bytes(), 'Canonical ledger and rendered mirror differ')
    mirror.unlink()
    return canonical


def seed(args):
    ledger = PermitProgress()
    observe(ledger, FIRST, issued=False)
    require(ledger.permits[KEY]['changes'] == [], 'Initial baseline produced a change')
    observe(ledger, CHANGED, issued=True)
    check_history(ledger, CHANGED)
    path = save(ledger, args.output)
    check_history(PermitProgress.load(path), CHANGED)
    manifest = {'synthetic': True, 'repository': args.repository, 'run_id': args.run_id, 'head_sha': args.head,
                'ledger_sha256': digest(path), 'verified_event_count': 1, 'verified_event_id': EVENT_ID}
    (args.output / MANIFEST).write_text(json.dumps(manifest, sort_keys=True) + '\n', encoding='utf-8')
    print(f'SYNTHETIC ledger seed saved. Run {args.run_id}. Head {args.head}. '
          f'Verified events 1. Event {EVENT_ID}. SHA-256 {manifest["ledger_sha256"]}.')


def verify(args):
    require(args.run_id != args.source_run_id and args.head != args.source_head,
            'The replay must run independently of the seed')
    require({path.name for path in args.checkpoint.iterdir()} == {LEDGER, MANIFEST},
            'The downloaded checkpoint must contain exactly the ledger and manifest')
    checkpoint = args.checkpoint / LEDGER
    manifest = json.loads((args.checkpoint / MANIFEST).read_text(encoding='utf-8'))
    actual = digest(checkpoint)
    require(manifest == {'synthetic': True, 'repository': args.repository, 'run_id': args.source_run_id,
                         'head_sha': args.source_head, 'ledger_sha256': actual,
                         'verified_event_count': 1, 'verified_event_id': EVENT_ID},
            'Checkpoint provenance, expected event, or independently computed SHA-256 did not match')

    ledger = PermitProgress.load(checkpoint)
    check_history(ledger, CHANGED)
    observe(ledger, CHANGED, issued=True)
    check_history(ledger, CHANGED)
    replay = save(ledger, args.output / 'same-observation')
    require(digest(replay) == actual, 'Replaying the exact observation changed checkpoint bytes')

    ledger = PermitProgress.load(replay)
    observe(ledger, LATER, issued=True)
    check_history(ledger, LATER)
    later = save(ledger, args.output / 'later-observation')
    check_history(PermitProgress.load(later), LATER)
    print(f'SYNTHETIC ledger replay passed. Seed run {args.source_run_id}. Seed head {args.source_head}. '
          f'Replay run {args.run_id}. Replay head {args.head}. SHA-256 {actual}. '
          f'Verified events 1. Event {EVENT_ID}. Duplicate events 0.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('seed', 'verify'))
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--repository', required=True)
    parser.add_argument('--run-id', required=True, type=int)
    parser.add_argument('--head', required=True)
    parser.add_argument('--checkpoint', type=Path)
    parser.add_argument('--source-run-id', type=int)
    parser.add_argument('--source-head')
    args = parser.parse_args()
    require(args.run_id > 0 and re.fullmatch(r'[a-f0-9]{40}', args.head), 'Invalid synthetic runner provenance')
    args.output = temporary_path(args.output)
    if args.stage == 'seed':
        seed(args)
    else:
        require(args.checkpoint and args.source_run_id and args.source_run_id > 0
                and args.source_head and re.fullmatch(r'[a-f0-9]{40}', args.source_head),
                'Replay requires an exact source run ID and head')
        args.checkpoint = temporary_path(args.checkpoint)
        verify(args)


if __name__ == '__main__':
    main()
