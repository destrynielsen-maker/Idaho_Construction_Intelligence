from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase


CHECK = Path(__file__).resolve().parents[1] / 'scripts' / 'check_refresh_base.py'


def git(directory, *args):
    return subprocess.run(['git', *args], cwd=directory, text=True, capture_output=True, check=True).stdout.strip()


def save_history(directory, value):
    (directory / 'history.json').write_text(value, encoding='utf-8')
    git(directory, 'add', 'history.json')
    git(directory, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', value)
    return git(directory, 'rev-parse', 'HEAD')


class RefreshHistoryBaselineTest(TestCase):
    def test_queued_checkout_uses_saved_history_and_mid_run_change_stops_publication(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            git(root, 'init', '-b', 'main', 'publisher')
            publisher = root / 'publisher'
            queued_revision = save_history(publisher, 'queued history')
            saved_revision = save_history(publisher, 'latest saved history')

            git(root, 'clone', '--branch', 'main', publisher.as_uri(), 'collector')
            collector = root / 'collector'
            collection_base = git(collector, 'rev-parse', 'HEAD')
            self.assertNotEqual(collection_base, queued_revision)
            self.assertEqual(collection_base, saved_revision)
            subprocess.run([sys.executable, str(CHECK), collection_base], cwd=collector, check=True,
                           text=True, capture_output=True)

            advanced = save_history(publisher, 'history written while collecting')
            check = subprocess.run([sys.executable, str(CHECK), collection_base], cwd=collector,
                                   text=True, capture_output=True)
            self.assertEqual(check.returncode, 1)
            self.assertIn(f'Main moved from {collection_base} to {advanced}', check.stderr)
            self.assertEqual(git(collector, 'rev-parse', 'HEAD'), collection_base)
            self.assertEqual((collector / 'history.json').read_text(encoding='utf-8'), 'latest saved history')
