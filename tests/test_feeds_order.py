import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from idaho_permits.feeds import ISSUED_FEED, _ordered, _write, write_all_feeds
from idaho_permits.models import Permit


def row(number, date, score):
    p = Permit('ID','Test',number,date,'New single family dwelling','1 Main','x','https://x')
    p.qualifies = True
    p.classification = 'SINGLE_FAMILY'
    p.score = score
    return p


class FeedOrderingTests(unittest.TestCase):
    def test_standard_feeds_are_newest_first(self):
        old_high = row('OLD','2022-12-01',50)
        new_low = row('NEW','2026-08-20',15)
        self.assertEqual([p.permit_number for p in _ordered([old_high,new_low])], ['NEW','OLD'])

    def test_top_opportunities_remain_score_first(self):
        old_high = row('OLD','2022-12-01',50)
        new_low = row('NEW','2026-08-20',40)
        self.assertEqual([p.permit_number for p in _ordered([new_low,old_high], score_first=True)], ['OLD','NEW'])

    def test_serialized_rss_preserves_newest_first_order(self):
        old_high = row('OLD','2022-12-01',50)
        new_low = row('NEW','2026-08-20',15)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'feed.xml'
            _write(path, 'Test Feed', [old_high, new_low], 'https://example.com/')
            root = ET.parse(path).getroot()
            guids = [item.findtext('guid') or '' for item in root.findall('./channel/item')]
        self.assertEqual(len(guids), 2)
        self.assertTrue(guids[0].endswith(':NEW'), guids)
        self.assertTrue(guids[1].endswith(':OLD'), guids)

    def test_existing_equal_rank_order_survives_ledger_reload_and_new_tie(self):
        a,b,c=[row(x,'2026-11-20',15) for x in ('A','B','C')]
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'feed.xml'
            _write(path,'Test',[a,b],'https://example.com/')
            _write(path,'Test',[c,b,a],'https://example.com/')
            guids=[x.text for x in ET.parse(path).findall('./channel/item/guid')]
            self.assertEqual(guids,[a.key,b.key,c.key])
            _write(path,'Test',[b,a,c],'https://example.com/')
            self.assertEqual([x.text for x in ET.parse(path).findall('./channel/item/guid')],guids)


class FeedContractTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.history = self.root / 'data' / 'rss-publications.json'

    def collect(self, permits, progress, day):
        write_all_feeds(self.root, permits, 'https://example.com/', progress=progress,
                        publication_path=self.history, generated_at=f'2026-12-{day:02d}T19:00:00+00:00')

    def feed(self, filename):
        return ET.parse(self.root / filename).find('channel')

    def test_issued_contract_requires_verified_kind_stage_and_date(self):
        published = row('264', '2026-11-12', 10)
        earlier = row('267', '2026-12-01', 30)
        excluded = [row(str(i), '2026-12-02', 20) for i in range(6)]
        verified = dict(record_kind='building_permit', stage='issued', issued_flag=True,
                        issue_date='2026-11-25', source_url='https://county.example/permit/264')
        progress = {published.key: verified, earlier.key: dict(verified, issue_date='2026-11-24')}
        for permit, override in zip(excluded, (
            {'record_kind': 'planning'},
            {'stage': 'review_approved_no_issue', 'review_date': '2026-11-19', 'issue_date': None},
            {'issued_flag': False},
            {'issue_date': '2026-11-31'},
            {'issue_date': None},
            {'evidence_conflicts': ['Issue date disagrees with source']},
        )):
            progress[permit.key] = dict(verified, **override)
        self.collect([published, earlier, *excluded], progress, 6)
        issued = self.feed(ISSUED_FEED)
        items = issued.findall('item')
        self.assertEqual([item.findtext('guid') for item in items], [published.key, earlier.key])
        self.assertIn('Verified Issued Permits', issued.findtext('title'))
        self.assertEqual(items[0].findtext('link'), verified['source_url'])
        self.assertIn('Official issue date: 2026-11-25', items[0].findtext('description'))
        self.assertEqual(parsedate_to_datetime(items[0].findtext('pubDate')),
                         datetime(2026, 12, 6, 19, tzinfo=timezone.utc))
        mixed = self.feed('new-construction.xml')
        self.assertIn('Mixed Stages', mixed.findtext('title'))
        self.assertEqual({item.findtext('guid') for item in mixed.findall('item')},
                         {p.key for p in [published, earlier, *excluded]})
        review = next(item for item in mixed.findall('item') if item.findtext('guid') == excluded[1].key)
        self.assertIn('Official building review date: 2026-11-19', review.findtext('description'))

    def test_legacy_date_migration_and_reentry_preserve_publication(self):
        permit = row('EXAMPLE', '2026-11-16', 10)
        permit.first_seen_at = '2026-11-26T13:00:00-07:00'
        existing = self.root / 'new-construction.xml'
        existing.write_text(f'<rss><channel><item><guid>{permit.key}</guid></item></channel></rss>',
                            encoding='utf-8')
        self.collect([permit], {}, 6)
        date = self.feed(existing.name).findtext('item/pubDate')
        self.assertEqual(parsedate_to_datetime(date), datetime(2026, 11, 26, 20, tzinfo=timezone.utc))
        self.collect([], {}, 7)
        self.assertEqual(self.feed(existing.name).findall('item'), [])
        self.collect([permit], {}, 8)
        self.assertEqual(self.feed(existing.name).findtext('item/pubDate'), date)

if __name__ == '__main__':
    unittest.main()
