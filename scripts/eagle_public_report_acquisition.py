"""Acquire official Eagle weekly PDFs through the normal public WebLink UI.

Read-only. Stop on access restrictions, login, robot challenge or robots denial.
No guessed document IDs, private API calls, tracker writes or publication.
"""
import argparse
import json
import re
import tempfile
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit, parse_qs
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from urllib.robotparser import RobotFileParser

import requests

HOST = "lf.cityofeagle.org"
ROOT = "https://" + HOST
FOLDER = ROOT + "/WebLink/Browse.aspx?id=100694&dbid=0&repo=CityofEagle"
PUBLIC_ENTRY = ROOT + "/WebLink/?dbid=0&repo=CityofEagle"
UA = "EaglePermitReportResearch"
RESTRICT = re.compile(r"verify (?:that )?you(?:'re| are) not a robot|human verification|captcha|access denied|sign in to continue|login required|authentication required", re.I)
REPORT = re.compile(r"^Building Permit Report\s*[-–]\s*(\d{1,2})[-./](\d{1,2})[-./](\d{4})$", re.I)
DIRECTORY_POLLS = 32
DIRECTORY_WAIT_MS = 250


class DirectoryNotReady(RuntimeError):
    pass
def check_robots():
    r = requests.get(ROOT + "/robots.txt", headers={"User-Agent": UA}, timeout=15, allow_redirects=False)
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise RuntimeError("robots policy unavailable: HTTP " + str(r.status_code))
    if "text/html" in r.headers.get("Content-Type", "").lower() or RESTRICT.search(r.text):
        raise RuntimeError("robots policy response was not usable")
    parser = RobotFileParser()
    parser.parse(r.text.lstrip("\ufeff").splitlines())
    if not all(parser.can_fetch(UA, u) for u in (PUBLIC_ENTRY, FOLDER)):
        raise RuntimeError("robots policy prohibits report acquisition")
    return parser

def allowed_url(url, robots):
    u = urlsplit(url)
    return u.scheme == "https" and u.netloc == HOST and (robots is None or robots.can_fetch(UA, url))

def report_date(label):
    m=REPORT.fullmatch(label.strip())
    if not m: return None
    try: return datetime(int(m[3]),int(m[1]),int(m[2])).date()
    except ValueError: return None

def public_href(url, robots, kind):
    if not allowed_url(url, robots): return False
    u=urlsplit(url)
    q=parse_qs(u.query)
    return (u.path.lower()=="/weblink/"+kind.lower()+".aspx"
            and q.get("repo")==["CityofEagle"] and q.get("dbid")==["0"]
            and len(q.get("id",[]))==1 and q["id"][0].isdigit())

def _document_id(url):
    return parse_qs(urlsplit(url).query).get("id", [None])[0]


def _at_directory(current, requested, robots):
    if not allowed_url(current, robots):
        return False
    if requested == PUBLIC_ENTRY:
        url = urlsplit(current)
        query = parse_qs(url.query)
        return (url.path.lower() in {"/weblink/", "/weblink/welcome.aspx"}
                and query.get("repo", ["CityofEagle"]) == ["CityofEagle"]
                and query.get("dbid", ["0"]) == ["0"])
    return public_href(current, robots, "Browse") and _document_id(current) == _document_id(requested)


def _visible_links(page, robots):
    links = set()
    visible = 0
    for frame in page.frames:
        rows = frame.locator("a[href]").evaluate_all(
            "(els)=>els.filter(e=>e.getClientRects().length).map(e=>[(e.innerText||e.textContent||'').trim(),e.href])"
        )
        visible += len(rows)
        for label, href in rows:
            label = " ".join(label.split())
            if label and len(label) <= 100 and any(public_href(href, robots, kind) for kind in ("Browse", "DocView")):
                links.add((label, href))
    return links, visible


def _folder_links(links, label, robots):
    return {href for text, href in links if text.casefold() == label.casefold() and public_href(href, robots, "Browse")}


def _directory(page, url, phase, guard, robots, ready):
    """Read a normal public directory once, then wait for stable visible links."""
    if not allowed_url(url, robots):
        raise RuntimeError("robots policy prohibits report acquisition")
    status = None
    if not _at_directory(page.url, url, robots):
        response = page.goto(url, wait_until="domcontentloaded", timeout=15000)
        if response is not None and type(response.status) is int and 100 <= response.status <= 599:
            status = response.status
    links, previous, settled = set(), None, False
    deadline = monotonic() + DIRECTORY_POLLS * DIRECTORY_WAIT_MS / 1000
    for attempt in range(DIRECTORY_POLLS):
        guard()
        at_directory = _at_directory(page.url, url, robots)
        links, visible = _visible_links(page, robots) if at_directory else (set(), None)
        if links == previous and ready(links):
            settled = True
            break
        previous = links
        if attempt == DIRECTORY_POLLS - 1 or monotonic() >= deadline:
            break
        page.wait_for_timeout(DIRECTORY_WAIT_MS)
    print(json.dumps({"eagle_discovery": {
        "phase": phase,
        "directory_id": _document_id(url),
        "http_status": status,
        "at_directory": at_directory,
        "visible_anchors": visible,
        "links": len(links),
        "dated_reports": sum(report_date(label) is not None and public_href(href, robots, "DocView")
                             for label, href in links),
        "ready": settled,
    }}), flush=True)
    if not settled:
        raise DirectoryNotReady("Public report directory did not become ready")
    return links


def _follow_folder(page, url, phase, label, guard, robots):
    matches = lambda links: _folder_links(links, label, robots)
    links = _directory(page, url, phase, guard, robots, matches)
    options = matches(links)
    if len({_document_id(href) for href in options}) != 1:
        raise RuntimeError("Public report directory has ambiguous folder links")
    return min(options)


def discover_reports(page, guard, robots, *, today=None):
    """Follow the public labels for Building Permits, Building Permit Reports and year."""
    today = today or datetime.now(ZoneInfo("America/Boise")).date()
    cutoff = today - timedelta(days=45)
    try:
        building = _follow_folder(page, PUBLIC_ENTRY, "entry", "Building Permits", guard, robots)
    except DirectoryNotReady:
        # This is the municipality's documented public Building Permits folder.
        # Access restrictions raise separately and never reach this fallback.
        building = FOLDER
    reports = _follow_folder(page, building, "building-permits", "Building Permit Reports", guard, robots)
    years = sorted({str(today.year), str(cutoff.year)}, reverse=True)
    folders = _directory(page, reports, "report-folder", guard, robots,
                         lambda links: any(_folder_links(links, year, robots) for year in years))
    candidates = {}
    for year in years:
        options = _folder_links(folders, year, robots)
        if not options:
            continue
        if len({_document_id(href) for href in options}) != 1:
            raise RuntimeError("Public report directory has ambiguous year links")
        folder = min(options)

        def has_reports(links):
            return any((day := report_date(label)) is not None and str(day.year) == year and
                       public_href(href, robots, "DocView") for label, href in links)

        links = _directory(page, folder, "year-" + year, guard, robots, has_reports)
        for label, href in sorted(links):
            day = report_date(label)
            if day and str(day.year) == year and cutoff <= day <= today and public_href(href, robots, "DocView"):
                candidates.setdefault(day, {})[_document_id(href)] = (day, label, href, folder)
        if len(candidates) >= 2:
            break
    if len(candidates) < 2:
        raise RuntimeError("Public year folders did not expose two recent weekly reports")
    newest = sorted(candidates, reverse=True)[:2]
    if any(len(candidates[day]) != 1 for day in newest):
        raise RuntimeError("Public report directory has ambiguous documents for a selected date")
    return [next(iter(candidates[day].values())) for day in newest]

def _download_button(context, report_href, robots):
    controls = []
    for viewer in context.pages:
        if (not public_href(viewer.url, robots, "DocView")
                or _document_id(viewer.url) != _document_id(report_href)):
            continue
        for frame in viewer.frames:
            buttons = frame.get_by_role("button", name="Download", exact=True)
            controls.extend(button for button in buttons.all() if button.is_visible())
    if len(controls) > 1:
        raise RuntimeError("public report viewer exposed ambiguous download controls")
    return controls[0] if controls else None


def verify_pdf(path):
    raw = path.read_bytes()
    if not raw.startswith(b"%PDF-") or len(raw) > 100_000_000:
        raise RuntimeError("not a bounded PDF")
    from eagle_report_parser import parse_report
    result = parse_report(path)
    counts = {}
    source_categories = {}
    candidate_label_misses = {}
    for row in result["records"]:
        kind = row["candidate_type"] or "other"
        counts[kind] = counts.get(kind, 0) + 1
        # Aggregate only category labels, not owner, address or contractor information.
        pair = (row["report_type"], row["use_class"])
        source_categories[pair] = source_categories.get(pair, 0) + 1
        if not row["candidate_type"] and row["use_class"].startswith(("New Home","New Commerc")):
            # Diagnostics intentionally contain only source category and a bounded
            # allowlisted scope indicator, never free-text owner/project details.
            desc=row["description"]
            scope=desc if desc in {"New Home","New Commercial","New Townhome","Core & shell construction"} else "other source scope"
            key=pair+(scope,)
            candidate_label_misses[key]=candidate_label_misses.get(key,0)+1
    return {k:v for k,v in result.items() if k!="records"} | {
        "bytes":len(raw), "candidate_counts":counts,
        "source_category_counts":[{"report_type":k[0],"use_class":k[1],"count":v} for k,v in sorted(source_categories.items())],
        "unmapped_new_label_counts":[{"report_type":k[0],"use_class":k[1],"scope":k[2],"count":v} for k,v in sorted(candidate_label_misses.items())],
        "candidate_valuation":sum(r["valuation"] for r in result["records"] if r["candidate_type"])}


def main():
    from playwright.sync_api import Error as PlaywrightError, sync_playwright, TimeoutError as PlaywrightTimeout

    args=argparse.ArgumentParser()
    args.add_argument('--output',type=Path,help='Temporary collector input, not a public export')
    options=args.parse_args()
    robots = check_robots()
    restricted = []
    with sync_playwright() as p, tempfile.TemporaryDirectory() as tmp:
        browser = p.chromium.launch(headless=True, channel="chrome")
        context = browser.new_context(accept_downloads=True, user_agent=UA + " (public permit report research)")
        # No stealth, challenge solving, authentication, or private endpoints.
        def route_handler(route):
            req = route.request
            u = urlsplit(req.url)
            if u.scheme not in ("http", "https"):
                return route.continue_()
            if u.netloc == HOST and not allowed_url(req.url, robots):
                restricted.append("robots")
                return route.abort()
            return route.continue_()
        context.route("**/*", route_handler)
        page = context.new_page()
        page.set_default_timeout(8000)
        def observe(response):
            if urlsplit(response.url).netloc == HOST and response.status in (401,403,429):
                restricted.append(str(response.status))
        context.on("response", observe)
        def guard():
            if restricted:
                raise RuntimeError("restricted public archive response: " + ",".join(sorted(set(restricted))))
            for pg in context.pages:
                if pg.is_closed() or pg.url == "about:blank":
                    continue
                if not allowed_url(pg.url, robots):
                    raise RuntimeError("unexpected or restricted viewer location")
                for fr in pg.frames:
                    try:
                        body = fr.locator("body").inner_text(timeout=3000)
                    except PlaywrightTimeout:
                        continue
                    if RESTRICT.search(body):
                        raise RuntimeError("public archive requires verification or authentication")
        try:
            discovered = discover_reports(page, guard, robots)
            print(json.dumps({"discovered_reports":[{"date":d.isoformat(),"title":l,"url":u} for d,l,u,f in discovered]}),flush=True)
            acquired=[]
            payload=[]
            downloads, pdf_responses=[], []
            def capture(response):
                if allowed_url(response.url, robots) and response.status==200 and "application/pdf" in response.headers.get("content-type","").lower():
                    pdf_responses.append(response)
            context.on("response",capture)
            def attach(new_page):
                new_page.on("download",lambda download: downloads.append(download))
            context.on("page",attach)
            attach(page)
            for report_day, report_title, report_href, report_folder in discovered:
                for viewer in context.pages:
                    if viewer!=page: viewer.close()
                _directory(page, report_folder, "report-link", guard, robots,
                           lambda links: (report_title, report_href) in links)
                downloads.clear(); pdf_responses.clear()
                # Open the exact visible public link. This also works when WebLink
                # intercepts the directory row's click to open a separate viewer.
                try:
                    page.goto(report_href, wait_until="domcontentloaded", timeout=15000)
                except PlaywrightError as error:
                    guard()
                    if not (downloads or pdf_responses):
                        raise RuntimeError("public report viewer navigation failed") from error
                clicked = False
                for _ in range(16):
                    guard()
                    if downloads:
                        break
                    if not clicked and (button := _download_button(context, report_href, robots)):
                        button.click(timeout=5000)
                        clicked = True
                    page.wait_for_timeout(1000)
                guard()
                dest = Path(tmp) / ("report-" + report_day.isoformat() + ".pdf")
                if downloads:
                    downloads[0].save_as(dest)
                else:
                    for response in pdf_responses:
                        try:
                            pdf_bytes = response.body()
                        except PlaywrightError:
                            # A browser-managed file may have no readable response body.
                            continue
                        if pdf_bytes.startswith(b"%PDF-"):
                            dest.write_bytes(pdf_bytes)
                            break
                    else:
                        raise RuntimeError("public report viewer did not deliver a PDF")
                from eagle_report_parser import parse_report
                try:
                    parsed = parse_report(dest)
                    summary = verify_pdf(dest)
                except ValueError as error:
                    raise RuntimeError("public Eagle report did not match the verified table layout") from error
                if parsed["period_start"]!=report_day.isoformat():
                    raise RuntimeError("document period does not match directory label")
                # Official report explicitly lists issuance date and source column names.
                if parsed["sha256"]=="55864c0276a4c958d7fcc0501e8a1c425ce78a9fd26f7b2814e90404ed606295":
                    assert parsed["visible_total"]==34 and parsed["printed_total"]==35
                    assert summary["candidate_counts"]=={"New single-family dwelling":18,"other":11,"New townhome":3,"New commercial construction":2}
                    assert summary["candidate_valuation"]==16841106
                payload.append({"document_url":report_href,"title":report_title,**parsed})
                acquired.append({"document_url":report_href,"title":report_title,**summary})
            if len(payload)!=2 or len({x["sha256"] for x in payload})!=2:
                raise RuntimeError("two distinct reports required")
            if options.output:
                options.output.write_text(json.dumps(payload),encoding="utf-8")
            print(json.dumps({"acquired":acquired,"production_writes":0}),flush=True)
        finally:
            browser.close()

if __name__ == "__main__":
    main()
