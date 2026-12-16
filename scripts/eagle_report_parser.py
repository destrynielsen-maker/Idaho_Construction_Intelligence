"""Parse the official Eagle weekly permit report's ruled table, not free text.
Owner names are deliberately omitted. A count mismatch remains partial evidence.
"""
import hashlib
import re
from datetime import datetime
from pathlib import Path
import pdfplumber

HEADER = ('Parcel #','Permit #','Issue Date','Parcel Address','Subdivision','Living Area','Contractor','Owner Name','Value of Improve','Description','Permit Type2','Use Class')
COLS = (0,1,2,4,7,8,13,14,15,16,17,18)
CLIPPED_NUMERIC_HEADER = (*HEADER[:5], 'Livin g', *HEADER[6:8], 'Value of Improvemen', *HEADER[9:])

def clean(s):
    return ' '.join((s or '').split())

def dt(s):
    return datetime.strptime(clean(s), '%m/%d/%Y').date().isoformat()

def integer(s):
    s = re.sub(r'[,\s]', '', s or '')
    if not re.fullmatch(r'\d+', s):
        raise ValueError('invalid numeric report field')
    return int(s)

def parse_report(path):
    data = Path(path).read_bytes()
    if not data.startswith(b'%PDF-') or not 1 <= len(data) <= 100_000_000:
        raise ValueError('invalid PDF')
    records, ids, totals = [], set(), []
    with pdfplumber.open(path) as doc:
        if not 1 <= len(doc.pages) <= 100:
            raise ValueError('unexpected page count')
        heading=doc.pages[0].extract_text() or ''
        m=re.search(r'(\d{1,2}/\d{1,2}/\d{4})\s*-\s*(\d{1,2}/\d{1,2}/\d{4})',heading)
        if not m:
            raise ValueError('missing issue report period')
        lo, hi = map(dt,m.groups())
        if lo > hi or (datetime.fromisoformat(hi)-datetime.fromisoformat(lo)).days > 7:
            raise ValueError('unexpected reporting period')
        clipped_numeric_header = False
        for n, pg in enumerate(doc.pages,1):
            page_text = pg.extract_text() or ''
            footer=re.findall(r'Page:\s*(\d+)\s+of\s+(\d+)',page_text,re.I)
            if len(footer)!=1 or tuple(map(int,footer[0]))!=(n,len(doc.pages)):
                raise ValueError('missing or inconsistent report page numbering')
            table=pg.extract_table()
            if not table or any(len(r)!=19 for r in table):
                raise ValueError('unexpected ruled table layout')
            if n==1:
                actual=tuple(clean(table[0][i]) for i in COLS)
                if actual[9] in {'Descriptio n', 'Descripti on', 'Descri ption'}:
                    actual = (*actual[:9], 'Description', *actual[10:])
                if actual not in (HEADER, CLIPPED_NUMERIC_HEADER):
                    raise ValueError('unexpected issue report columns: '+repr(actual))
                clipped_numeric_header = actual == CLIPPED_NUMERIC_HEADER
            for row_number, r in enumerate(table):
                r=[clean(x) for x in r]
                if n == 1 and row_number == 1 and clipped_numeric_header:
                    # The last line of these two headings can spill into the
                    # first data row in the city's compact PDF layout.
                    r[8] = r[8].removeprefix('A ')
                    r[15] = r[15].removeprefix('t ')
                if r[1]=='Permit #':
                    continue
                if not any(r):
                    continue
                if re.fullmatch(r'Total Records:\s*\d+',r[0]):
                    totals.append(int(re.search(r'\d+',r[0]).group()))
                    continue
                if (n == len(doc.pages) and row_number == len(table) - 1 and r[0] in {'Total Records:', 'Total'}
                        and re.fullmatch(r'\d{1,2}/\d{1,2}/\d{4}', r[4]) and not any(r[1:4] + r[5:])):
                    if r[0] == 'Total':
                        # In this layout the count is printed on the next line, outside the ruled cell.
                        wrapped = re.findall(rf'(?m)^Total[ \t]+{re.escape(r[4])}[ \t]*\nRecords:[ \t]*(\d+)[ \t]*$', page_text)
                        if len(wrapped) != 1:
                            raise ValueError('unverified wrapped report total')
                        totals.append(int(wrapped[0]))
                    # The older Total Records: layout can print only the report date.
                    continue
                if not re.fullmatch(r'\d{4,12}',r[1]):
                    raise ValueError('unrecognized nonempty report row')
                permit_id=r[1]; issue=dt(r[2])
                if permit_id in ids or not lo<=issue<=hi or not r[4]:
                    raise ValueError('duplicate, missing address or date out of period')
                ids.add(permit_id)
                description,ptype,use=r[16:19]
                kind=None
                if (ptype,use) in {
                    ('Building Residenti','New Home-'),
                    ('Building Residentia','New Home-'),
                    ('Building Residentia','New Home- Single Family'),
                    ('Building Residentia','New Hom e- Single Family'),
                    ('Building Residential','New Home Single'),
                    ('Building Residential','New Home- Single'),
                }:
                    if description=='New Home': kind='New single-family dwelling'
                    elif description=='New Townhome' and ptype=='Building Residenti' and use=='New Home-': kind='New townhome'
                elif (ptype,use) in {('Building Commer','New Commerc'),('Building Commercial','New Commerci')}:
                    if description in ('New Commercial','Core & shell construction'): kind='New commercial construction'
                # The City's PDF clips this company name. A partial label cannot establish contractor identity.
                contractor = None if r[13] == 'TH CONSTRUCTIO' else r[13] or None
                records.append(dict(permit_number=permit_id,issued_date=issue,address=r[4],subdivision=r[7],apn=r[0] or None,contractor=contractor,valuation=integer(r[15]),living_area_sqft=integer(r[8]),description=description,report_type=ptype,use_class=use,candidate_type=kind,source_page=n))
        if len(totals)>1 or (totals and totals[0]<len(ids)) or not ids:
            raise ValueError(f'invalid printed record total: controls={totals}, visible={len(ids)}')
        total=totals[0] if totals else None
    return dict(sha256=hashlib.sha256(data).hexdigest(),period_start=lo,period_end=hi,printed_total=total,visible_total=len(ids),complete=total is not None and total==len(ids),records=records)
