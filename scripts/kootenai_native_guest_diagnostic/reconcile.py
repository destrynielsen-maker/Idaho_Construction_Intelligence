"""Diagnostic-only decoder for the County's small single-sheet BIFF8 export."""

from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import which
from struct import error as StructError, unpack_from
from subprocess import SubprocessError, run
import sys


def report_cells(data):
    assert data[:2] == b'\x09\x08', 'Expected a BIFF8 Workbook stream'
    pos = 0
    records = []
    while pos + 4 <= len(data):
        kind, size = unpack_from('<HH', data, pos)
        if not kind:
            break
        body = data[pos + 4:pos + 4 + size]
        assert len(body) == size
        pos += 4 + size
        records.append((kind, body))
    assert sum(kind == 0x0085 for kind, _ in records) == 1, 'Expected one worksheet'
    table_pos = next(i for i, (kind, _) in enumerate(records) if kind == 0x00FC)
    assert records[table_pos + 1][0] != 0x003C, 'Use a complete BIFF parser for continued string records'
    body = records[table_pos][1]
    string_total = unpack_from('<I', body, 4)[0]
    pos = 8
    strings = []
    for _ in range(string_total):
        length, flags = unpack_from('<HB', body, pos)
        pos += 3
        assert not (flags & 0xF2), flags
        formatting = 0
        extension = 0
        if flags & 8:
            formatting = unpack_from('<H', body, pos)[0]
            pos += 2
        if flags & 4:
            extension = unpack_from('<I', body, pos)[0]
            pos += 4
        wide = bool(flags & 1)
        chars = length * (2 if wide else 1)
        strings.append(body[pos:pos+chars].decode('utf-16le' if wide else 'latin-1'))
        pos += chars + formatting * 4 + extension
    assert pos == len(body)
    rows = {}
    for kind, body in records:
        if kind == 0x00FD:
            row, column, _, index = unpack_from('<HHHI', body)
            rows.setdefault(row, {})[column] = strings[index]
        elif kind == 0x0204:
            row, column, _, length, flags = unpack_from('<HHHHB', body)
            assert flags in (0, 1) and len(body) == 9 + length * (1 + flags)
            rows.setdefault(row, {})[column] = body[9:].decode('utf-16le' if flags else 'latin-1')
        elif kind == 0x0203:
            row, column, _, number = unpack_from('<HHHd', body)
            rows.setdefault(row, {})[column] = number
    return rows, Counter(kind for kind, _ in records)


def reconcile(data):
    rows, _ = report_cells(data)
    title = rows[1][3].strip()
    dates = re.fullmatch(r'Activity Report - Permits\s+Date Issued from (\d+/\d+/2026) to (\d+/\d+/2026)', title)
    assert dates, title
    start, end = (datetime.strptime(date, '%m/%d/%Y').date().isoformat() for date in dates.groups())
    issuer = rows[1][0]
    assert issuer == 'iMS', issuer
    assert [rows[i][2] for i in (4, 5, 6)] == ['Number', 'Location', 'Description']
    assert [rows[6][i] for i in (4, 5)] == ['Milestone', 'Issued']
    type_expected, subtype_expected, totals = {}, {}, []
    permits = {}
    record_type = subtype = None
    for row, columns in sorted(rows.items()):
        heading = columns.get(0, '').strip()
        typ = re.fullmatch(r'(RESIDENTIAL BUILDING|COMMERCIAL BUILDING) \((\d+)\)', heading)
        total = re.fullmatch(r'Total Permits Issued: (\d+)', heading)
        sub = re.fullmatch(r'(.+) \((\d+)\)', columns.get(1, '').strip())
        if typ:
            record_type = typ[1]
            assert record_type not in type_expected
            type_expected[record_type] = int(typ[2])
            subtype = None
        elif sub:
            subtype = sub[1]
            assert record_type and (record_type, subtype) not in subtype_expected
            subtype_expected[(record_type, subtype)] = int(sub[2])
        elif total:
            totals.append(int(total[1]))
        permit = columns.get(2, '').strip()
        if not re.fullmatch(r'(?:RES|COM)\d{2}-\d{3,5}', permit):
            continue
        assert record_type and subtype and permit not in permits
        issued = datetime.strptime(columns[5].strip(), '%m/%d/%y').date().isoformat()
        assert start <= issued <= end and columns[4].strip() == 'Issued'
        address = rows[row + 1][2].strip()
        scope = rows[row + 2][2].strip()
        assert address and scope and not re.fullmatch(r'(?:RES|COM)\d{2}-\d{3,5}', address)
        permits[permit] = dict(row=row+1, permit_id=permit, issue_date=issued, status='Issued',
                               permit_type=record_type, permit_subtype=subtype,
                               address=address, scope=scope)
    assert totals == [len(permits)]
    assert Counter(row['permit_type'] for row in permits.values()) == type_expected
    assert Counter((row['permit_type'],row['permit_subtype']) for row in permits.values()) == subtype_expected
    return dict(format='BIFF8 OLE', authority='Kootenai County',
                origin='https://ims.kcgov.us/ims/Reports?cat=Permits',
                reporting_start=start, reporting_end=end, printed_total=totals[0],
                confirmed_type_counts=type_expected, permits=list(permits.values()))


CONTROL_DATE = "2026-12-15"
EXPECTED = {
    "RES26-1858": (CONTROL_DATE, "NEW ONE FAMILY DWELLING"),
    "RES26-2023": (CONTROL_DATE, "BUILDING EXTERIOR"),
}
OLE_SIGNATURE = bytes.fromhex("d0cf11e0a1b11ae1")
MAX_BYTES = 128 * 1024


def verify(path):
    size = path.stat().st_size
    assert len(OLE_SIGNATURE) < size <= MAX_BYTES
    with path.open("rb") as report:
        assert report.read(len(OLE_SIGNATURE)) == OLE_SIGNATURE
    reader = which("7z") or which("7zz")
    assert reader, "Runner has no native Compound reader"
    extraction = run(
        [reader, "x", "-tCompound", "-so", str(path), "Workbook"],
        capture_output=True,
        check=True,
        timeout=12,
    )
    assert not extraction.stderr and 0 < len(extraction.stdout) <= MAX_BYTES
    receipt = reconcile(extraction.stdout)
    assert receipt["reporting_start"] == receipt["reporting_end"] == CONTROL_DATE
    assert receipt["printed_total"] == 2
    assert receipt["confirmed_type_counts"] == {"RESIDENTIAL BUILDING": 2}
    actual = {
        row["permit_id"]: (row["issue_date"], row["permit_subtype"])
        for row in receipt["permits"]
    }
    assert actual == EXPECTED
    return {
        "official_issuer": receipt["authority"],
        "verified_issue_date": CONTROL_DATE,
        "printed_issued_building_rows": receipt["printed_total"],
        "rows": actual,
        "native_ole_sha256": sha256(path.read_bytes()).hexdigest(),
        "workbook_stream_sha256": sha256(extraction.stdout).hexdigest(),
    }


if __name__ == "__main__":
    try:
        print(json.dumps(verify(Path(sys.argv[1])), sort_keys=True))
    except (AssertionError, OSError, SubprocessError, ValueError, IndexError, KeyError, StopIteration, StructError):
        sys.exit("County native report failed the exact date, format, issued row, or subtotal checks.")
