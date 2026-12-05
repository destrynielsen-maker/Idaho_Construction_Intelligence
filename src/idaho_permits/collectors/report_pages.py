from __future__ import annotations
import re
from calendar import monthrange
from datetime import date,datetime
from urllib.parse import urljoin,urlparse
import requests
from bs4 import BeautifulSoup
from .base import CollectorResult
from .issued_progress import issued_progress
from .common import discover_links,get,pdf_text
from ..models import Permit

class LatestPermitReportCollector:
    def __init__(self,name,landing_url,include):
        self.name=name; self.landing_url=landing_url; self.include=include

    def collect(self):
        links=discover_links(self.landing_url,self.include)
        candidates=[(a,u) for a,u in links if '.pdf' in u.lower() or '/DocumentCenter/View/' in u]
        if not candidates:
            return CollectorResult(self.name,self.landing_url,[],f'No discoverable report links matched {self.include}; source remains visible for manual prospecting')
        label,url=candidates[-1]
        response=get(url,referer=self.landing_url)
        ctype=response.headers.get('content-type','').lower()
        if 'pdf' not in ctype and not response.content.startswith(b'%PDF'):
            return CollectorResult(self.name,url,[],f'Latest report link was not a PDF ({label}); source remains visible for manual prospecting')
        text=pdf_text(response.content)
        return CollectorResult(self.name,url,parse_generic(text,self.name,url),f'Latest discovered report: {label}')

class MeridianDirectCollector:
    """City-published issued-construction reports with content-based freshness."""
    name='Meridian'
    landing_url='https://about.meridiancity.org/community-development/building/construction-reports/'
    alternate_index_url='https://meridiancity.org/community-development/building/construction-reports/'
    official_hosts={'about.meridiancity.org','data.meridiancity.org','meridiancity.org','www.meridiancity.org'}
    seed_freshness_days=14
    seed_reports=(
        ('2026-11-16 through 2026-11-22','https://about.meridiancity.org/media/0v2dk25y/weekly-reports-11162026-11222026.pdf'),
        ('2026-11-09 through 2026-11-15','https://about.meridiancity.org/media/dh5iko1f/weekly-reports-1192026-11152026.pdf'),
        ('2026-11-02 through 2026-11-08','https://about.meridiancity.org/media/2supipdx/weekly-reports-1122026-1182026.pdf'),
        ('October 2026 detailed monthly','https://about.meridiancity.org/media/radihw1g/bldgmonthlypermits.pdf'),
        # Published as Full Report, with the calendar period confirmed by the City's November summary.
        ('2026-11-01 through 2026-11-30','https://about.meridiancity.org/media/3felue53/building-monthlypermits.pdf'),
    )

    @staticmethod
    def _report_end(label):
        dates=re.findall(r'\b20\d{2}-\d{2}-\d{2}\b',label or '')
        if not dates:return None
        try:return date.fromisoformat(dates[-1])
        except ValueError:return None

    @staticmethod
    def _asset_url(url):
        parsed=urlparse(url)
        return (parsed.scheme=='https' and parsed.netloc in MeridianDirectCollector.official_hosts
                and parsed.path.startswith('/media/') and parsed.path.lower().endswith('.pdf'))

    @staticmethod
    def _period_end(text,label,url):
        # Some weekly downloads are misleadingly titled "FOR THE MONTH" internally.
        # Preserve the City's linked weekly interval (filename/explicit seed label),
        # but validate actual freshness against labeled Issued values parsed from the body.
        seed_end=MeridianDirectCollector._report_end(label)
        if seed_end:return seed_end
        filename=urlparse(url).path.rsplit('/',1)[-1]
        matches=re.findall(r'(?<!\d)\d{6,8}(?!\d)',filename)
        if 'week' in filename.lower() and len(matches)>=2:
            try:return datetime.strptime(matches[-1],'%m%d%Y').date()
            except ValueError:pass
        if re.search(r'BUILDING PERMITS FOR THE MONTH',text,re.I):
            month=re.search(r'^\s*([A-Z]{3})\s+(20\d{2})\s*$',text[:1500],re.I|re.M)
            if month:
                try:
                    start=datetime.strptime(' '.join(month.groups()),'%b %Y').date()
                    return start.replace(day=monthrange(start.year,start.month)[1])
                except ValueError:pass
        return None

    @classmethod
    def _index_reports(cls, response):
        current=urlparse(response.url)
        if (current.scheme!='https' or current.netloc not in cls.official_hosts
                or current.path.rstrip('/')!=urlparse(cls.landing_url).path.rstrip('/')):
            raise ValueError('unexpected city index URL')
        html=BeautifulSoup(response.text,'html.parser')
        links=[]
        for a in html.find_all('a',href=True):
            label=' '.join(a.stripped_strings)
            match=re.fullmatch(r'Week ([1-5])|Full Report',label,re.I)
            asset=urljoin(response.url,a['href'])
            if match and cls._asset_url(asset):
                links.append((int(match[1]) if match[1] else 6,label,asset))
        if not links:
            raise ValueError('no publisher-linked official PDFs')
        accepted=[]; rejected=[]; recent=None
        for slot,label,url in sorted(links):
            end=cls._period_end('',label,url)
            if slot<6 and end and recent and end<=recent:
                rejected.append(f'{label} points to earlier period ending {end.isoformat()}')
                continue
            if slot<6 and end: recent=end
            accepted.append((label,url))
        return accepted,rejected

    @staticmethod
    def _alternate_allowed(exc):
        if isinstance(exc,requests.HTTPError):
            return exc.response is not None and exc.response.status_code in {404,408,410,500,502,503,504}
        return not isinstance(exc,requests.exceptions.SSLError) and isinstance(exc,(requests.Timeout,requests.ConnectionError))

    def collect(self):
        discovery_note=''; index_issues=[]; candidates=[]; rejected=[]
        for index in (self.landing_url,self.alternate_index_url):
            try:
                candidates,rejected=self._index_reports(get(index,timeout=15))
                if index!=self.landing_url:
                    discovery_note='City standard index used after primary index failed; '
                break
            except (requests.RequestException,ValueError) as exc:
                code=exc.response.status_code if isinstance(exc,requests.HTTPError) and exc.response is not None else None
                index_issues.append(str(code or type(exc).__name__))
                if not self._alternate_allowed(exc):break
        if not candidates:
            discovery_note=f'City index unavailable ({", ".join(index_issues)}); '
        # Preserve the source URL and retrieval behavior of previously verified
        # assets when both official hosts link the same media object.
        seed_by_path={urlparse(url).path:(label,url) for label,url in self.seed_reports}
        candidates=[seed_by_path.get(urlparse(url).path,(label,url)) for label,url in candidates]
        fetched=[]; failures=[]; seen=set()
        for label,url in [*candidates,*self.seed_reports]:
            if url in seen:continue
            seen.add(url)
            if len(seen)>9:break
            try:
                response=get(url,referer=self.landing_url)
                if not self._asset_url(response.url) or not response.content.startswith(b'%PDF'):
                    raise ValueError('not an official permit PDF')
                text=pdf_text(response.content)
                if not re.search(r'BUILDING PERMITS FOR THE (WEEK|MONTH)',text[:1500],re.I) or 'CITYOFMERIDIAN' not in re.sub(r'\s+','',text[:1500]).upper():
                    raise ValueError('unrecognized City construction report')
                period_end=self._period_end(text,label,url)
                dates=[]
                for token in re.findall(r'(?im)^\s*Issued:\s*(\d{1,2}/\d{1,2}/20\d{2})\b',text):
                    try:dates.append(datetime.strptime(token,'%m/%d/%Y').date())
                    except ValueError:pass
                if not dates or max(dates)>date.today() or period_end and max(dates)>period_end:
                    raise ValueError('missing, future or conflicting issue dates')
                rows=parse_meridian(text,self.name,url)
                fetched.append((max(dates),period_end,label,url,rows))
            except Exception as exc:
                failures.append(f'{label}: {type(exc).__name__}')

        if not fetched:
            raise RuntimeError(f'{discovery_note}No validated City PDF assets; {", ".join(failures[:4])}')
        # Later issued coverage wins an overlap. Prefer the official weekly record when otherwise equal.
        fetched.sort(key=lambda f:(f[0],f[1] or date.min,bool(re.search(r'week',f[2]+' '+f[3],re.I)),f[3]),reverse=True)
        newest,period_end,_,source_url,_=fetched[0]
        unique={}
        for _,_,_,_,rows in fetched:
            for p in rows:
                previous=unique.get(p.key)
                if previous is None or p.issued_date>previous.issued_date:
                    unique[p.key]=p
        age=(date.today()-newest).days
        status='stale' if age>self.seed_freshness_days else 'degraded' if failures or rejected or not candidates else 'ok'
        note=(discovery_note+f'{len(fetched)} verified City report(s); {len(unique)} unique new-construction candidates. '
              f'Latest labeled issue date {newest.isoformat()} ({age} days old); '
              f'report period end {(period_end.isoformat() if period_end else "unverified")}.')
        if status=='stale':note+=f' WARNING: latest verified issue date is older than {self.seed_freshness_days} days.'
        if rejected:note+=' Index link skipped: '+', '.join(rejected)+'.'
        if failures:note+=' Unavailable/invalid assets: '+', '.join(failures[:4])+'.'
        permits = list(unique.values())
        progress = [issued_progress(permit, evidence_version='meridian-issued-report-v1',
                                    party_role='contractor', source_role='City report Contractor field')
                    for permit in permits]
        return CollectorResult(self.name, source_url, permits, note, status=status,
                               latest_issued_date=newest.isoformat(),
                               report_period_end=period_end.isoformat() if period_end else None,
                               progress=progress, progress_complete=status == 'ok',
                               progress_source_name='Meridian permit report')

def parse_meridian(text,jurisdiction,url):
    """Parse Meridian's tokenized PDF extraction by permit block.

    pypdf emits labels and values on separate lines (``Permit #`` then the number, ``Issued:``
    then the date, etc.). Report section headings are recognized only at report boundaries, so
    words such as ``RESIDENTIAL`` inside a project description cannot change the active section.
    """
    lines=[re.sub(r'\s+',' ',x).strip() for x in text.splitlines() if x.strip()]
    out=[]
    current_category=''
    current_subtype=''
    section_at={}
    permit_seen=False

    for i,line in enumerate(lines):
        upper=line.upper()
        is_category=upper in {'COMMERCIAL','RESIDENTIAL'}
        boundary_before=(not permit_seen) or (i>0 and lines[i-1].upper()=='PERMITS') or any(
            x.upper()=='BUILDING PERMITS FOR THE WEEK' for x in lines[max(0,i-4):i]
        )
        if is_category and boundary_before and i+1 < len(lines):
            current_category=upper
            current_subtype=lines[i+1].strip()
            section_at[i]=(current_category,current_subtype)
        if line.lower()=='permit #':
            permit_seen=True

    heading_indexes=set(section_at)
    category=''; subtype=''
    for i,line in enumerate(lines):
        if i in section_at:
            category,subtype=section_at[i]
            continue
        if line.lower()!='permit #':
            continue
        if i+1 >= len(lines):
            continue
        pno=lines[i+1].strip()
        if not re.fullmatch(r'[A-Z0-9-]*\d[A-Z0-9-]*',pno,re.I):
            continue

        end=len(lines)
        for j in range(i+2,len(lines)):
            if lines[j].lower()=='permit #' or j in heading_indexes:
                end=j
                break
        block=lines[i:end]
        subtype_lower=(subtype or '').lower()
        if 'new' not in subtype_lower and 'shell' not in subtype_lower:
            continue

        def after(label, *, wrap_organization=False):
            target=label.lower()
            for pos,value in enumerate(block[:-1]):
                if value.lower()!=target:
                    continue
                result=block[pos+1]
                continuation=block[pos+2] if pos+2 < len(block) else ''
                if wrap_organization and re.fullmatch(
                    r"(?:[A-Z][A-Z .&'-]* )?(?:INC\.?|LLC|CORP\.?|LTD\.?|LP|LLP)", continuation
                ):
                    result=f'{result} {continuation}'
                return result
            return ''

        issued_raw=after('Issued:')
        try: issued=datetime.strptime(issued_raw,'%m/%d/%Y').date().isoformat()
        except ValueError: continue

        address=after('Address:')
        if not address:
            continue

        valuation=None
        value_raw=after('Valuation:')
        if value_raw:
            try: valuation=float(value_raw.replace('$','').replace(',','').strip())
            except ValueError: valuation=None

        contractor=after('Contractor:', wrap_organization=True) or None
        if contractor and (re.search(r'^property owner|^(?:to be determined|tbd|unknown|none|owner.builder|homeowner)$',contractor,re.I)
                           or contractor.endswith(':')):
            contractor=None

        project_parts=[]
        for pos,value in enumerate(block):
            if value.lower()=='project description:':
                project_parts=block[pos+1:]
                break
        stop_labels={'TOTAL VALUE:','PERMITS'}
        clean_project=[]
        for value in project_parts:
            if value.upper() in stop_labels:
                break
            clean_project.append(value)
        project=' '.join(clean_project).strip() or None

        units=None
        for pos,value in enumerate(block):
            match=re.search(r'#\s*of\s*Units:\s*(\d+)',value,re.I)
            if match:
                units=int(match.group(1)); break
            if re.search(r'#\s*of\s*Units:\s*$',value,re.I) and pos+1 < len(block):
                next_value=block[pos+1].strip()
                if next_value.isdigit(): units=int(next_value)
                break

        building_use=project
        raw={'section':f'{category} {subtype}'.strip(),
             'issue_date_label':'Issued:',
             'contractor_role':'City report Contractor field; GC unverified' if contractor else None}
        if category=='COMMERCIAL' and subtype_lower=='new' and re.fullmatch(r'C-MULTI-20\d{2}-\d+',pno,re.I):
            # The City's permit code and report section identify new multifamily work.
            # The full scope includes ancillary trades that should stay as evidence.
            permit_type=building_use='New Multifamily'
            raw['project_description']=project
            project=project.split(' - ',1)[0] if project else None
        elif category=='RESIDENTIAL' and 'new' in subtype_lower:
            permit_type='New Residential'
        elif 'shell' in subtype_lower:
            permit_type='Commercial Shell Building'
        else:
            permit_type='Commercial New'

        out.append(Permit(
            state='ID',jurisdiction=jurisdiction,permit_number=pno,issued_date=issued,
            permit_type=permit_type,address=address,source_name=f'{jurisdiction} permit report',
            source_url=url,project_name=project,building_use=building_use,units=units,
            valuation=valuation,contractor=contractor,status='Issued',raw=raw,
        ))
    return out

def parse_generic(text,jurisdiction,url):
    lines=[re.sub(r'\s+',' ',x).strip() for x in text.splitlines() if x.strip()]
    out=[]
    date_re=re.compile(r'\b(0?[1-9]|1[0-2])[/-](0?[1-9]|[12]\d|3[01])[/-](20\d\d)\b')
    permit_re=re.compile(r'\b(?:[A-Z]{1,8}-[A-Z]{1,12}-\d{4}-\d{3,6}|[A-Z]{1,8}-\d{4,}[A-Z0-9-]*|(?:BLD|BLDG|BP|RES|COM|SFR|MFR)[- ]?[A-Z0-9-]*\d[A-Z0-9-]*)\b',re.I)
    address_re=re.compile(r'\b\d{1,6}\s+[A-Z0-9].*\b(?:ST|AVE|RD|DR|LN|WAY|CT|BLVD|HWY|PL|PKWY|CIR|TER)\b',re.I)
    signals=('commercial new','residential new','new single','single family dwelling','new commercial','new building','new residential','townhome','town home','duplex','fourplex','multifamily','multi-family','apartment','shell building','shell')
    for idx,line in enumerate(lines):
        if not any(s in line.lower() for s in signals): continue
        nearby=lines[max(0,idx-8):min(len(lines),idx+12)]
        chunk=' | '.join(nearby)
        dm=date_re.search(chunk); pm=permit_re.search(chunk)
        addr=next((x for x in nearby if address_re.search(x)), '')
        if not (dm and pm and addr): continue
        pno=pm.group(0).strip(); issued=datetime.strptime(dm.group(0).replace('-','/'),'%m/%d/%Y').date().isoformat()
        if any(p.permit_number==pno for p in out): continue
        valuation=None
        money=re.findall(r'\$([\d,]+(?:\.\d{2})?)',chunk)
        if money:
            try: valuation=max(float(x.replace(',','')) for x in money)
            except ValueError: pass
        project=next((x.split(':',1)[1].strip() for x in nearby if x.lower().startswith('project description:') and ':' in x),line)
        contractor=None
        for x in nearby:
            if x.lower().startswith('contractor:'):
                contractor=x.split(':',1)[1].strip() or None
                break
        out.append(Permit('ID',jurisdiction,pno,issued,line,addr,f'{jurisdiction} permit report',url,project_name=project,valuation=valuation,contractor=contractor,raw={'context':chunk}))
    return out

MeridianCollector=lambda: MeridianDirectCollector()
NampaCollector=lambda: LatestPermitReportCollector('Nampa','https://www.cityofnampa.us/427/Permit-Reports',('08/03/2026','08/10/2026','08/17/2026','08/24/2026','August 2026'))
