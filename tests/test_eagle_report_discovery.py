from contextlib import redirect_stdout
from datetime import date
from io import StringIO
import json
from subprocess import CalledProcessError, TimeoutExpired
import unittest
from unittest.mock import patch
from urllib.robotparser import RobotFileParser

from idaho_permits.collectors.eagle_reports import _acquisition_failure, collect_reports
from scripts import eagle_public_report_acquisition as acquisition


TODAY = date(2026, 11, 29)
WELCOME = acquisition.ROOT + '/WebLink/Welcome.aspx?dbid=0&repo=CityofEagle&cr=1'
REPORTS = acquisition.ROOT + '/WebLink/Browse.aspx?id=149500&dbid=0&repo=CityofEagle'
YEAR = acquisition.ROOT + '/WebLink/Browse.aspx?id=757930&dbid=0&repo=CityofEagle'
OTHER_YEAR_FOLDER = acquisition.ROOT + '/WebLink/Browse.aspx?id=754028&dbid=0&repo=CityofEagle'


def document(number):
    return acquisition.ROOT + f'/WebLink/DocView.aspx?id={number}&dbid=0&repo=CityofEagle'


def diagnostic_lines(output):
    return [json.loads(line)['eagle_discovery'] for line in output.splitlines()]


class _DirectoryPage:
    def __init__(self, snapshots):
        self.url = 'about:blank'
        self.frames = [self]
        self.snapshots = snapshots
        self.visits = []
        self.poll = 0

    def goto(self, url, **options):
        self.visits.append(url)
        self.url = WELCOME if url == acquisition.PUBLIC_ENTRY else url
        self.poll = 0

    def wait_for_timeout(self, milliseconds):
        assert milliseconds == acquisition.DIRECTORY_WAIT_MS
        self.poll += 1

    def locator(self, selector):
        assert selector == 'a[href]'
        return self

    def evaluate_all(self, _):
        frames = self.snapshots[self.visits[-1]]
        return frames[min(self.poll, len(frames) - 1)]


def snapshots(*reports):
    # The provider can render directory links asynchronously after the initial page load.
    return {
        acquisition.PUBLIC_ENTRY: [[], [('BUILDING PERMITS', acquisition.FOLDER)]],
        acquisition.FOLDER: [[('2026', OTHER_YEAR_FOLDER)], [('2026', OTHER_YEAR_FOLDER), ('Building Permit Reports', REPORTS)]],
        REPORTS: [[('2026', YEAR)]],
        YEAR: [[], list(reports)],
    }


class EagleDiscoveryTests(unittest.TestCase):
    def test_public_entry_labeled_hierarchy_and_waits_for_visible_report_links(self):
        page = _DirectoryPage(snapshots(
            ('Building Permit Report - 11-9-2026', document(815026)),
            ('Building Permit Report - 11-16-2026', document(816425)),
            ('Building Permit Report - 10-05-2026', document(809384)),
            ('Building Permit Report - 11-30-2026', document(817001)),
            ('Building Permit Report - 11-23-2026', 'https://example.test/public-record'),
        ))
        with redirect_stdout(StringIO()) as output:
            results = acquisition.discover_reports(page, lambda: None, None, today=TODAY)
        self.assertEqual(page.visits, [acquisition.PUBLIC_ENTRY, acquisition.FOLDER, REPORTS, YEAR])
        self.assertEqual([(day.isoformat(), href) for day, _, href, _ in results],
                         [('2026-11-16', document(816425)), ('2026-11-09', document(815026))])
        evidence = diagnostic_lines(output.getvalue())
        self.assertEqual([item['phase'] for item in evidence], ['entry', 'building-permits', 'report-folder', 'year-2026'])
        self.assertTrue(all(item['ready'] for item in evidence))
        self.assertNotIn('example.test', output.getvalue())

    def test_incomplete_and_ambiguous_recent_results_fail_closed(self):
        one = ('Building Permit Report - 11-16-2026', document(816425))
        two = ('Building Permit Report - 11-9-2026', document(815026))
        ambiguous = ('Building Permit Report - 11/16/2026', document(816426))
        cases = (((one,), 'did not expose two recent weekly reports'),
                 ((one, two, ambiguous), 'ambiguous documents for a selected date'))
        for links, reason in cases:
            with self.subTest(reason=reason), redirect_stdout(StringIO()), self.assertRaisesRegex(RuntimeError, reason):
                acquisition.discover_reports(_DirectoryPage(snapshots(*links)), lambda: None, None, today=TODAY)

    def test_unrendered_entry_uses_the_known_public_building_folder(self):
        pages = snapshots(('Building Permit Report - 11-09-2026', document(815026)),
                          ('Building Permit Report - 11-16-2026', document(816425)))
        pages[acquisition.PUBLIC_ENTRY] = [[('Owner information', acquisition.FOLDER)]]
        page = _DirectoryPage(pages)
        with redirect_stdout(StringIO()) as output:
            result = acquisition.discover_reports(page, lambda: None, None, today=TODAY)
        self.assertEqual(page.visits, [acquisition.PUBLIC_ENTRY, acquisition.FOLDER, REPORTS, YEAR])
        self.assertEqual(len(result), 2)
        self.assertEqual(diagnostic_lines(output.getvalue())[0],
                         {'phase':'entry', 'directory_id':None, 'links':1, 'dated_reports':0, 'ready':False,
                          'http_status':None, 'at_directory':True, 'visible_anchors':1})
        self.assertNotIn('Owner information', output.getvalue())

    def test_unavailable_directory_distinguishes_location_and_visible_links_without_another_request(self):
        from types import SimpleNamespace

        for at_directory, rows, expected in [
            (True, [], 'expected location, 0 visible anchors'),
            (True, [('private label', 'https://example.invalid/?private')], 'expected location, 1 visible anchors'),
            (False, [], 'unexpected location'),
        ]:
            with self.subTest(expected=expected):
                page = _DirectoryPage({acquisition.FOLDER: [rows]})
                def navigate(url, **options):
                    page.visits.append(url)
                    page.url = url if at_directory else WELCOME
                    return SimpleNamespace(status=200)
                page.goto = navigate
                with redirect_stdout(StringIO()) as output, self.assertRaises(acquisition.DirectoryNotReady):
                    acquisition._follow_folder(page, acquisition.FOLDER, 'building-permits',
                                               'Building Permit Reports', lambda: None, None)
                self.assertEqual(page.visits, [acquisition.FOLDER])
                self.assertNotIn('private', output.getvalue())
                error = CalledProcessError(1, ['browser'], output=output.getvalue())
                detail = _acquisition_failure(error)
                self.assertIn('0 links, 0 dated, waiting, HTTP 200, ' + expected, detail)
                self.assertNotIn('private', detail)

    def test_invalid_diagnostic_values_never_reach_the_failure_summary(self):
        for status, location, count in [('private', 'private', 'private'), (True, 1, True), (999, True, -1),
                                        (99, True, 100001), (200.5, False, 1)]:
            line = json.dumps({'eagle_discovery': {'phase':'entry', 'directory_id':None, 'links':0,
                              'dated_reports':0, 'ready':False, 'http_status':status, 'at_directory':location,
                              'visible_anchors':count}})
            message = _acquisition_failure(CalledProcessError(1, ['browser'], output=line))
            self.assertEqual(message, 'public archive browser step did not complete; discovery entry/root: '
                                      '0 links, 0 dated, waiting')

    def test_publisher_policy_and_browser_restriction_stop_before_following_links(self):
        week = ('Building Permit Report - 11-16-2026', document(816425))
        page = _DirectoryPage(snapshots(week))
        rules = RobotFileParser()
        rules.parse(['User-agent: *', 'Disallow: /WebLink/Browse.aspx', 'Disallow: /WebLink/browse.aspx'])
        with redirect_stdout(StringIO()), self.assertRaisesRegex(RuntimeError, 'robots policy prohibits report acquisition'):
            acquisition.discover_reports(page, lambda: None, rules, today=TODAY)
        self.assertEqual(page.visits, [acquisition.PUBLIC_ENTRY])

        def restricted():
            raise RuntimeError('public archive requires verification or authentication')

        page = _DirectoryPage(snapshots(week))
        with self.assertRaisesRegex(RuntimeError, 'requires verification'), redirect_stdout(StringIO()):
            acquisition.discover_reports(page, restricted, None, today=TODAY)
        self.assertEqual(page.visits, [acquisition.PUBLIC_ENTRY])

    def test_failure_surfaces_only_allowlisted_browser_reason_and_discovery_fields(self):
        valid = {'phase': 'year-2026', 'directory_id': '757930', 'links': 40, 'dated_reports': 36, 'ready': True}
        lines = [json.dumps({'eagle_discovery':{**valid, 'phase':'record private text'}}),
                 json.dumps({'eagle_discovery':{**valid, 'directory_id':'secret query token'}}),
                 json.dumps({'eagle_discovery':valid}), 'unrelated JSON rows']
        error = CalledProcessError(1, ['browser'], output='\n'.join(lines),
                                   stderr='private inputs\nRuntimeError: Public year folders did not expose two recent weekly reports')
        self.assertEqual(_acquisition_failure(error), 'Public year folders did not expose two recent weekly reports; '
                         'discovery year-2026/757930: 40 links, 36 dated, ready')
        with patch('idaho_permits.collectors.eagle_reports.subprocess.run', side_effect=error) as execution:
            with self.assertRaisesRegex(RuntimeError, 'discovery year-2026/757930'):
                collect_reports()
        self.assertEqual(execution.call_args.kwargs['timeout'], 180)
        error.stderr = 'RuntimeError: unrelated private text with token'
        self.assertNotIn('private', _acquisition_failure(error))
        timeout = TimeoutExpired(['browser'], 180, output='\n'.join(lines).encode())
        self.assertEqual(_acquisition_failure(timeout), 'public archive browser exceeded its timeout; '
                         'discovery year-2026/757930: 40 links, 36 dated, ready')
