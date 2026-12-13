"""Verify the exact Caldwell City report file and optionally its saved index link offline."""

import argparse
from hashlib import file_digest
from html.parser import HTMLParser
import json
from pathlib import Path
from urllib.parse import urljoin

from idaho_permits.collectors.caldwell_reviewed import ARCHIVE_FILE, ARCHIVE_URL, REPORT_URL, REVIEWED_PAGE


class ReportIndex(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = set()

    def handle_starttag(self, tag, attrs):
        if tag == "a" and (href := dict(attrs).get("href")):
            self.links.add(urljoin(ARCHIVE_URL, href))


def verify_report_file(report, edition, index_html=None):
    with report.open("rb") as source:
        if source.read(5) != b"%PDF-":
            raise ValueError("The Caldwell City source file lacks the expected PDF header.")
        source.seek(0)
        digest = file_digest(source, "sha256").hexdigest()
    if (report.stat().st_size != edition["pdf_bytes"] or digest != edition["sha256"]
            or edition["url"] != REPORT_URL or edition["reviewed_page"] != REVIEWED_PAGE):
        raise ValueError("The Caldwell source differs from the reviewed November edition.")
    if index_html is not None:
        index = ReportIndex()
        index.feed(index_html.read_text(encoding="utf-8"))
        if REPORT_URL not in index.links:
            raise ValueError("The saved Caldwell City index lacks the exact reviewed report link.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--index-html", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    edition = json.loads((root / ARCHIVE_FILE).read_text(encoding="utf-8"))
    verify_report_file(args.pdf, edition, args.index_html)
    print(f"Verified Caldwell November report SHA-256 {edition['sha256']} and page-{REVIEWED_PAGE} review citation.")
    if args.index_html:
        print("The saved City index contains the exact reviewed report link.")


if __name__ == "__main__":
    main()
