"""Bounded reader for the one-sheet BIFF8 export from County Permit Activity."""
from collections import Counter
from datetime import datetime
from hashlib import sha256
from shutil import which
from struct import unpack_from
import re
import subprocess


MAX_BYTES = 128 * 1024
NUMBER = re.compile(r'(RES|COM)\d{2}-\d{3,5}')


def _shared_strings(body):
    count = unpack_from('<I', body, 4)[0]
    position, strings = 8, []
    for _ in range(count):
        length, flags = unpack_from('<HB', body, position)
        position += 3
        if flags & 0xF2:
            raise ValueError('Unexpected County string layout')
        formatting = extension = 0
        if flags & 8:
            formatting = unpack_from('<H', body, position)[0]
            position += 2
        if flags & 4:
            extension = unpack_from('<I', body, position)[0]
            position += 4
        wide = flags & 1
        end = position + length * (1 + wide)
        strings.append(body[position:end].decode('utf-16le' if wide else 'latin-1'))
        position = end + formatting * 4 + extension
    if position != len(body):
        raise ValueError('Incomplete County string table')
    return strings


def _cells(stream):
    if not stream.startswith(b'\x09\x08') or len(stream) > MAX_BYTES:
        raise ValueError('Invalid County workbook stream')
    rows, sheets, ends, position = {}, 0, 0, 0
    strings = None
    while position + 4 <= len(stream):
        kind, size = unpack_from('<HH', stream, position)
        if not kind:
            break
        body = stream[position + 4:position + 4 + size]
        if len(body) != size:
            raise ValueError('Truncated County workbook')
        position += 4 + size
        if kind == 0x0085:
            sheets += 1
        elif kind == 0x000A:
            ends += 1
        elif kind == 0x00FC:
            strings = _shared_strings(body)
        elif kind == 0x003C:
            raise ValueError('County workbook requires a continued record reader')
        elif kind in (0x00FD, 0x0204):
            row, column = unpack_from('<HH', body)
            if kind == 0x00FD:
                text = strings[unpack_from('<I', body, 6)[0]]
            else:
                length, wide = unpack_from('<HB', body, 6)
                if wide not in (0, 1) or len(body) != 9 + length * (1 + wide):
                    raise ValueError('Invalid County inline string')
                text = body[9:].decode('utf-16le' if wide else 'latin-1')
            if column in rows.setdefault(row, {}):
                raise ValueError('Duplicate County worksheet cell')
            rows[row][column] = text.strip()
    if sheets != 1 or ends != 2:
        raise ValueError('Expected one complete County worksheet')
    return rows


def read_workbook(path, start, end):
    if not 8 < path.stat().st_size <= MAX_BYTES:
        raise ValueError('Unexpected County report size')
    content = path.read_bytes()
    if not content.startswith(bytes.fromhex('d0cf11e0a1b11ae1')):
        raise ValueError('Expected the County Excel report')
    executable = which('7z') or which('7zz')
    if not executable:
        raise RuntimeError('County report requires the runner Compound reader')
    extraction = subprocess.run(
        [executable, 'x', '-tCompound', '-so', str(path), 'Workbook'],
        timeout=12, capture_output=True, check=True,
    )
    if extraction.stderr:
        raise ValueError('County workbook extraction reported a warning')
    return parse_rows(_cells(extraction.stdout), start, end), sha256(content).hexdigest()


def parse_rows(rows, start, end):
    title = re.fullmatch(
        r'Activity Report - Permits\s+Date Issued from (\d+/\d+/20\d\d) to (\d+/\d+/20\d\d)', rows[1][3])
    if (not title or rows[1][0] != 'iMS'
            or [datetime.strptime(value, '%m/%d/%Y').date() for value in title.groups()] != [start, end]
            or [rows[i][2] for i in (4, 5, 6)] != ['Number', 'Location', 'Description']
            or [rows[6][i] for i in (4, 5)] != ['Milestone', 'Issued']):
        raise ValueError('Unexpected County issue window or headings')
    types, subtypes, totals, permits = {}, {}, [], {}
    category = subtype = None
    for index, cells in sorted(rows.items()):
        heading = cells.get(0, '')
        if group := re.fullmatch(r'(RESIDENTIAL BUILDING|COMMERCIAL BUILDING) \((\d+)\)', heading):
            category, subtype = group[1], None
            if category in types:
                raise ValueError('Repeated County building group')
            types[category] = int(group[2])
        elif group := re.fullmatch(r'(.+) \((\d+)\)', cells.get(1, '')):
            subtype = group[1]
            if not category or (category, subtype) in subtypes:
                raise ValueError('Invalid County subtype group')
            subtypes[category, subtype] = int(group[2])
        elif total := re.fullmatch(r'Total Permits Issued: (\d+)', heading):
            totals.append(int(total[1]))
        number = cells.get(2, '')
        if not NUMBER.fullmatch(number):
            if index > 6 and (4 in cells or 5 in cells):
                raise ValueError('Unrecognized County permit number')
            continue
        issued = datetime.strptime(cells[5], '%m/%d/%y').date()
        address, scope = rows[index + 1][2], rows[index + 2][2]
        # The Milestone cell can advance while the separate Issued column retains
        # the original date. These two excluded classes still count in the report.
        finaled_exclusion = (cells[4] == 'Finaled' and category == 'RESIDENTIAL BUILDING'
                             and subtype in {'BUILDING EXTERIOR', 'AG EXEMPT'})
        if (not category or not subtype or not number.startswith(category[:3]) or number in permits
                or (cells[4] != 'Issued' and not finaled_exclusion) or not start <= issued <= end
                or not address or not scope or NUMBER.fullmatch(address) or NUMBER.fullmatch(scope)):
            raise ValueError('Unverified County identity, issuance or scope')
        permits[number] = dict(permit_id=number, issue_date=issued.isoformat(), row=index + 1, milestone=cells[4],
                               permit_type=category, permit_subtype=subtype, address=address, scope=scope)
    if (totals != [len(permits)]
            or Counter(row['permit_type'] for row in permits.values()) != types
            or Counter((row['permit_type'], row['permit_subtype']) for row in permits.values()) != subtypes):
        raise ValueError('County workbook totals do not reconcile')
    return list(permits.values())
