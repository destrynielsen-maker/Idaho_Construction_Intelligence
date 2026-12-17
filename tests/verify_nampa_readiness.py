"""Read only one City guest window. Replay the result without publishing."""
from datetime import date, datetime, timezone
from pathlib import Path

from idaho_permits.collectors.nampa_css import PROGRESS_SOURCE, collect_css
from idaho_permits.progress import PermitProgress


def verify():
    ledger = PermitProgress.load(Path('data/permit-progress.json'))
    known = {r['permit_id']: r['issue_date'] for r in ledger.permits.values()
             if r['issuer'] == 'Nampa' and r['source_name'] == PROGRESS_SOURCE and r['issued_flag']
             and '2026-12-11' <= r['issue_date'] <= '2026-12-17'}
    assert len(known) == 18 and known['RES-18865-2026'] == '2026-12-14'
    batch = collect_css(date(2026, 12, 17))
    assert batch.progress_coverage_start == '2026-12-11' and batch.report_period_end == '2026-12-17'
    actual = {r['permit_id']: r['issue_date'] for r in batch.progress}
    missing = sorted(known.keys() - actual.keys())
    print(f'Residential result summary ({len(actual)} verified), missing prior IDs: {missing}. {batch.note}')
    assert batch.progress_complete and batch.status == 'degraded'  # Scoped City coverage remains partial.
    assert len(actual) == len(batch.progress) == len(batch.permits)
    assert actual == {p.permit_number: p.issued_date for p in batch.permits}
    assert known.items() <= actual.items()
    assert all(r['issued_flag'] is True and r['source_status'] == 'Issued' for r in batch.progress)
    prior = {k: (r['first_observed_at'], list(r['changes'])) for k, r in ledger.permits.items()}
    stamp = datetime.now(timezone.utc).isoformat()
    for _ in range(2):
        ledger.observe(PROGRESS_SOURCE, batch.source_url, batch.progress, stamp, complete=True,
                       coverage_start=batch.progress_coverage_start, coverage_end=batch.report_period_end,
                       latest_official_record_date=batch.latest_issued_date)
        assert all((ledger.permits[k]['first_observed_at'], ledger.permits[k]['changes']) == old
                   for k, old in prior.items())
        assert len(ledger.permits) == len(prior) + len(actual.keys() - known.keys())
    print(f'{len(actual)} verified issued residential permits. All 18 retained IDs and dates reconciled. '
          f'Latest issue {batch.latest_issued_date}. Duplicate-free replay in memory.')


if __name__ == '__main__':
    verify()
