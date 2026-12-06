from datetime import date, datetime, timezone
import sys
import unittest
from unittest.mock import patch

import requests

from idaho_permits.classify import classify_permit
from idaho_permits.collectors.idaho_falls import FIELDS, LAYER_URL, QUERY_URL, IdahoFallsPermitCollector
from idaho_permits.progress import PermitProgress


def timestamp(value):
    return int(datetime.fromisoformat(value).timestamp() * 1000)


META = {
    'name': 'All PLL Cases',
    'objectIdField': 'CaObjectId',
    'dateFieldsTimeReference': None,
    'advancedQueryCapabilities': {'supportsPagination': True},
    'fields': [{'name': field, 'type': 'esriFieldTypeDate' if field == 'DateIssued' else 'esriFieldTypeString'}
               for field in FIELDS],
}


def case(id, object_id, issued, **fields):
    return {'attributes': {
        'CaseNumber': id, 'CaObjectId': object_id,
        'CaseGroup': 'Building', 'CaseTypeDesc': 'Res New Construction Permit',
        'CaseStatus': 'ISSUED', 'IsIssued': 1, 'BusCaseDesc': fields.get('CaseTypeDesc', 'Res New Construction Permit'),
        'DateIssued': timestamp(issued), 'DateAccepted': timestamp(issued) + 60000,
        'CaseName': '', 'Location': 'Official site text', **fields,
    }}


class FixtureSession:
    def __init__(self, rows, *, fail_page=False, final_count=None):
        self.rows = rows
        self.counts = 0
        self.final_count = final_count
        self.fail_page = fail_page
        self.calls = []

    def get(self, url, *, params, timeout):
        self.calls.append((url, params))
        if url == LAYER_URL:
            payload = META
        elif params.get('returnCountOnly'):
            self.counts += 1
            payload = {'count': self.final_count if self.counts == 2 and self.final_count is not None else len(self.rows)}
        else:
            self.assert_query(url)
            if self.fail_page:
                raise TimeoutError('fixture source unavailable')
            start = params['resultOffset']
            end = start + params['resultRecordCount']
            payload = {'features': self.rows[start:end], 'exceededTransferLimit': end < len(self.rows)}
        return type('FixtureResponse', (), {
            'raise_for_status': lambda self: None,
            'json': lambda self: payload,
        })()

    @staticmethod
    def assert_query(url):
        if url != QUERY_URL:
            raise AssertionError('unexpected source endpoint')


class IdahoFallsCollectorTests(unittest.TestCase):
    def setUp(self):
        self.collector = IdahoFallsPermitCollector()
        self.collector.page_size = 2

    def test_exact_date_and_disjoint_counted_pages(self):
        control = case('COM26-00119', 161878, '2026-11-12T15:09:00+00:00',
                       CaseTypeDesc='Com New Construction Permit')
        local_previous_day = case('RES26-00659', 162002, '2026-12-05T00:04:00+00:00',
                                  CaseStatus='REINSP_FEE', CaseName='SFR')
        townhome = case('RES26-00356', 161270, '2026-11-24T18:04:00+00:00',
                        CaseStatus='ISSUED2', CaseName='Townhome')
        unknown_housing = case('RES26-00647', 161873, '2026-11-10T21:17:00+00:00')
        fixture = FixtureSession([control, local_previous_day, townhome, unknown_housing])
        result = self.collector.collect(fixture, today=date(2026, 12, 5))
        issue_days = {p.permit_number: p.issued_date for p in result.permits}
        self.assertEqual(issue_days, {
            'COM26-00119': '2026-11-12', 'RES26-00659': '2026-12-04',
            'RES26-00356': '2026-11-24', 'RES26-00647': '2026-11-10',
        })
        self.assertEqual(result.latest_issued_date, '2026-12-04')
        self.assertEqual(result.progress_coverage_end, '2026-12-05')
        self.assertEqual({row['issued_flag'] for row in result.progress}, {True})
        self.assertIsNone(result.progress[0]['received_date'])
        self.assertEqual(result.progress[0]['source_status'], 'REINSP_FEE')
        self.assertEqual({p.permit_number: classify_permit(p).classification for p in result.permits}, {
            'COM26-00119': 'COMMERCIAL', 'RES26-00659': 'SINGLE_FAMILY',
            'RES26-00356': 'MULTIFAMILY', 'RES26-00647': 'OTHER',
        })
        self.assertTrue(all(p.contractor is p.owner is p.units is None for p in result.permits))
        self.assertEqual([params['resultOffset'] for _, params in fixture.calls if 'resultOffset' in params], [0, 2])
        self.assertIn("TIMESTAMP '2026-11-06 07:00:00'", fixture.calls[1][1]['where'])
        self.assertIn("TIMESTAMP '2026-12-06 07:00:00'", fixture.calls[1][1]['where'])

    def test_never_treats_planning_trade_approval_or_partial_work_as_new_building(self):
        local_day = '2026-11-12T15:09:00+00:00'
        rows = [
            case('RES26-00562', 1, local_day, CaseGroup='Planning'),
            case('RES26-00563', 2, local_day, IsIssued=0),
            case('RES26-00564', 3, local_day, CaseTypeDesc='Res Elec Permit - Add/Ext Circuit'),
            case('RES26-00565', 4, local_day, CaseName='Detached garage'),
            case('RES26-00566', 5, local_day, CaseName='Duplex', ProjectDesc='Foundation only'),
            case('RES26-00567', 6, local_day, CaseName='SFR - Phase 1: grading only'),
            case('COM26-00092', 7, local_day, CaseTypeDesc='Com New Construction Permit',
                 CaseName='Phase 2 - shell'),
        ]
        result = self.collector.collect(FixtureSession(rows), today=date(2026, 11, 17))
        self.assertEqual(result.permits, [])
        self.assertEqual(result.progress, [])
        self.assertTrue(result.progress_complete)
        self.assertIsNone(result.latest_issued_date)
        self.assertEqual(result.progress_coverage_end, '2026-11-17')

    def test_duplicate_count_drift_and_failed_refresh_preserve_retained_evidence(self):
        positive = case('RES26-00562', 1, '2026-11-12T15:09:00+00:00', CaseName='SF residence')
        today = date(2026, 11, 16)
        result = self.collector.collect(FixtureSession([positive]), today=today)
        history = PermitProgress()
        history.observe(result.progress_source_name, result.source_url, result.progress, '2026-11-16T20:00:00+00:00',
                        complete=True, coverage_start=result.progress_coverage_start,
                        coverage_end=result.progress_coverage_end)
        remembered = {k: v.copy() for k, v in history.permits.items()}
        for fixture, error in [
            (FixtureSession([positive, positive]), RuntimeError),
            (FixtureSession([positive], final_count=2), RuntimeError),
            (FixtureSession([positive], fail_page=True), TimeoutError),
        ]:
            with self.subTest(error=error), self.assertRaises(error):
                self.collector.collect(fixture, today=today)
        self.assertEqual(history.permits, remembered)

    def test_independent_window_preserves_dst_offset(self):
        self.collector.window_days = 15
        fixture = FixtureSession([])
        self.collector.collect(fixture, today=date(2026, 11, 15))
        self.assertIn("TIMESTAMP '2026-11-01 06:00:00'", fixture.calls[1][1]['where'])
        self.assertIn("TIMESTAMP '2026-11-16 07:00:00'", fixture.calls[1][1]['where'])


def run_hosted_cityworks_check():
    """Read the agreed 30-day official acceptance window without writing history."""
    collector = IdahoFallsPermitCollector()
    with requests.Session() as session, patch.object(session, 'get', wraps=session.get) as get:
        result = collector.collect(session, today=date(2026, 12, 5))
        offsets = [call.kwargs['params']['resultOffset'] for call in get.call_args_list
                   if 'resultOffset' in call.kwargs['params']]
        assert offsets[:2] == [0, 200], f'Expected counted pagination, received offsets {offsets}'
        assert result.progress_complete and result.progress_coverage_start == '2026-11-06'
        assert result.progress_coverage_end == '2026-12-05'
        assert result.latest_issued_date == '2026-12-04'
        by_id = {permit.permit_number: classify_permit(permit) for permit in result.permits}
        progress = {row['permit_id']: row for row in result.progress}
        assert len(by_id) == len(result.permits) == len(progress) == len(result.progress)
        expected = {
            'COM26-00119': ('2026-11-12', 'Com New Construction Permit', 'COMMERCIAL'),
            'COM26-00092': ('2026-11-23', 'Com New Construction Permit', 'COMMERCIAL'),
            'RES26-00356': ('2026-11-24', 'Res New Construction Permit', 'MULTIFAMILY'),
            'RES26-00380': ('2026-11-24', 'Res New Construction Permit', 'OTHER'),
            'RES26-00659': ('2026-12-04', 'Res New Construction Permit', 'SINGLE_FAMILY'),
        }
        for number, evidence in expected.items():
            permit = by_id[number]
            assert (permit.issued_date, permit.permit_type, permit.classification) == evidence, number
            assert progress[number]['issuer'] == 'Idaho Falls'
            assert progress[number]['record_kind'] == 'building_permit'
            assert progress[number]['issued_flag'] is True and progress[number]['issue_date'] == evidence[0]
        assert by_id['RES26-00380'].qualifies is False
        millis = by_id['RES26-00659'].raw['official_issue_timestamp_ms']
        assert datetime.fromtimestamp(millis / 1000, tz=timezone.utc).date() == date(2026, 12, 5)

        excluded = {
            'COM26-00118': 'Com Building Shell Only Permit',
            'FDN26-00065': 'Res Foundation Permit',
            'RES26-00663': 'Res Roofing Permit',
            'SPL26-011': 'Site Plan - Site Development',
        }
        quoted_ids = ', '.join(f"'{number}'" for number in excluded)
        response = session.get(QUERY_URL, params={
            'where': f'CaseNumber IN ({quoted_ids})',
            'outFields': 'CaseNumber,CaseTypeDesc', 'returnGeometry': 'false', 'f': 'json',
        }, timeout=(10, 30))
        response.raise_for_status()
        source = {row['attributes']['CaseNumber']: row['attributes']['CaseTypeDesc']
                  for row in response.json()['features']}
        assert source == excluded
        assert not excluded.keys() & by_id.keys()
        print(f'Idaho Falls verified {len(by_id)} official issuances across {len(offsets)} counted pages; '
              f'{sum(p.qualifies for p in by_id.values())} classified issued records.')


if __name__ == '__main__':
    if sys.argv[1:] == ['--hosted-cityworks']:
        run_hosted_cityworks_check()
    else:
        unittest.main()
