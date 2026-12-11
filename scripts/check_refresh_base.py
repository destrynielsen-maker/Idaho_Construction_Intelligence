"""Require the saved Idaho history to remain at the collection baseline."""

import subprocess
import sys


def verify_current_main(collection_base):
    subprocess.run(['git', 'fetch', '--no-tags', 'origin', 'refs/heads/main'], check=True)
    current_main = subprocess.check_output(['git', 'rev-parse', 'FETCH_HEAD'], text=True).strip()
    if current_main != collection_base:
        raise SystemExit(f'Main moved from {collection_base} to {current_main} during collection. '
                         'Start a new collection from the saved history before publishing.')


if __name__ == '__main__':
    verify_current_main(sys.argv[1])
