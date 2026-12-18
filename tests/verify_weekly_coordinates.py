"""Read-only pypdf checks for the five corrected opportunities, still excluded from progress."""
from datetime import date


# Item -> permit, first page, issue/status page, PDF baselines (bottom left),
# address-column x, date, valuation, fees (both billed and paid).
_ROWS = {
    '3542': ('RES26-0714', 1, 2, 70.56, 546.96, 517.92, 199.01, '2026-08-04', 205547.20, 4536.55),
    '3554': ('RES26-1176', 4, 4, 546.96, 517.92, 488.86, 198.98, '2026-08-19', 448318.34, 6471.84),
    '3563': ('RES26-0870', 1, 1, 206.69, 192.17, 148.58, 202.85, '2026-09-02', 271614.63, 5137.53),
    '3575': ('RES26-0220', 1, 1, 353.59, 324.55, 295.51, 203.69, '2026-09-18', 217388.20, 4150.66),
    '3580': ('RES26-1463', 3, 3, 209.57, 195.05, 165.98, 209.93, '2026-09-22', 580771.78, 8856.55),
}


def _cells(page):
    # Each field uses an explicit text matrix. pypdf can reset the visitor's
    # matrix to zero on currency fields, so capture the preceding Tm directly.
    cells = []
    pos = None

    def before(op, args, cm, tm):
        nonlocal pos
        if op == b'Tm':
            pos = tuple(map(float, args[4:]))

    def visit(text, cm, tm, font, size):
        if text.strip():
            cells.append((*pos, ' '.join(text.split())))

    page.extract_text(visitor_operand_before=before, visitor_text=visit)
    return sorted(cells, key=lambda cell: (-cell[1], cell[0]))


def verify_coordinates(doc, pdf, saved):
    """Call after file hash verification. Return the set of checked permit numbers."""
    item = doc['url'].rsplit('/', 1)[-1]
    if item not in _ROWS:
        return set()
    number, first, last, top, issue, status, site, iso, value, fee = _ROWS[item]
    key = f'ID:KOOTENAI COUNTY:{number}'
    record = saved[key]

    def check(ok, label):
        if not ok:
            raise ValueError(f'{number} weekly evidence mismatch ({label})')

    check([r['page'] for r in doc['excluded'] if r['id'] == number] == [first], 'hold')
    check(record.key == key and record.source_url == doc['url'] and record.issued_date == iso
          and record.status == 'Issued' and record.valuation == value, 'retained identity')
    pages = {p: _cells(pdf.pages[p - 1]) for p in {1, first, last}}
    head = 'Permit/Issued' if item == '3580' else 'Permit/Issue'
    check([t for x, y, t in pages[1] if 543 < y < 545] ==
          [head, 'Type/SubType/Status', 'Address/Parcel No', 'Owner/Contractor',
           'Valuation', 'Total Fees', 'Fees Paid'], 'column order')
    upper = [(x, y, t) for x, y, t in pages[first] if (issue if first == last else 40) < y <= top]
    lower = [(x, y, t) for x, y, t in pages[last] if status < y <= issue]
    end = [(x, y, t) for x, y, t in pages[last] if y == status]
    day = date.fromisoformat(iso)
    check([(y, t) for x, y, t in upper + lower if abs(x - 24) < .2] ==
          [(top, number), (issue, f'{day.month}/{day.day}/{day.year}')], 'permit and date')
    check([t for x, y, t in upper + lower + end if 65 <= x < site - 1] ==
          ['RESIDENTIAL BUILDING', 'NEW ONE FAMILY', 'DWELLING', 'Issued'], 'type and status')
    check([t for x, y, t in end if x >= site - 1] ==
          ['Permit Title:', record.project_name], 'scope')
    check([(round(x - site, 1), t) for x, y, t in upper if x > 500 and y == top] ==
          [(328.4, f'${value:,.2f}'), (425.7, f'${fee:,.2f}'), (512.5, f'${fee:,.2f}')],
          'valuation and fees')
    # The parcel occupies the address column only on the lower (issue) row.
    address = ' '.join(t for x, y, t in upper if site - 1 <= x < site + 100)
    check(address == record.address, 'jobsite')
    check(any(abs(x - site - 138.02) < .1 and y == top for x, y, t in upper), 'owner line')
    if item == '3580':
        check(not address and record.owner is None, 'unavailable address')
    roles = [(y, t) for x, y, t in lower if abs(x - site - 138.02) < .1]
    firm = record.contractor or ''
    if item == '3563':
        # A wrapped contractor label repeats its final three words after a bar.
        check([y for y, t in roles] == [issue, 178.58, 165.02], 'contractor baselines')
        firm += ' | ' + ' '.join(firm.split()[1:])
    else:
        check([y for y, t in roles] == ([] if item in {'3554', '3575'} else [issue]), 'contractor line')
    check(' '.join(t for y, t in roles) == firm, 'contractor')
    return {number}
