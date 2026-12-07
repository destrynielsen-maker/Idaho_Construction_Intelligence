"""Read-only replay of actual downloaded Eagle reports on a copy of current-main data."""
import csv
import json
from pathlib import Path
import shutil
import sys
import tempfile
import math
import xml.etree.ElementTree as ET
from unittest.mock import patch
from collections import Counter

from idaho_permits import pipeline
from idaho_permits.collectors.eagle import EaglePermitCollector
from idaho_permits.collectors.eagle_reports import parse_batch
from idaho_permits.storage import load_permits

def ledger(path):
    return {k:p.to_dict() for k,p in load_permits(path).items()}

def stable(p):
    return {k:v for k,v in p.items() if k!="last_seen_at"}

def public(path):
    return {p["key"]:p for p in json.loads(path.read_text())["permits"]}

def builders(path):
    rows=json.loads(path.read_text())
    assert len({x["contractor"] for x in rows})==len(rows)
    return {x["contractor"]:x for x in rows}

def feed_items(path):
    rows=ET.parse(path).findall('./channel/item')
    for row in rows: row.tail=None
    result={r.findtext('guid'):ET.tostring(r,encoding='unicode') for r in rows}
    assert len(result)==len(rows) and all(result)
    return result

def compare_outputs(root, expected, verified_issued):
    old=builders(Path('public/data/builders.json'))
    prior_rank=list(old)
    prior_scores={k:(v['score_total'],v['count']) for k,v in old.items()}
    new=builders(root/'public/data/builders.json')
    for p in expected.values():
        name=p.get('contractor')
        if not name: continue
        row=old.setdefault(name,dict(contractor=name,count=0,score_total=0,valuation_total=0))
        row['count']+=1; row['score_total']+=p['score']; row['valuation_total']+=p['valuation'] or 0
    assert set(new)==set(old)
    for k,v in old.items():
        assert new[k]['count']==v['count'] and new[k]['score_total']==v['score_total']
        assert math.isclose(new[k]['valuation_total'],v['valuation_total'],abs_tol=0.01,rel_tol=0)
    # No reshuffling of equally-ranked unchanged builders.
    unchanged={k for k in prior_rank if prior_scores[k]==(new[k]['score_total'],new[k]['count'])}
    assert [k for k in prior_rank if k in unchanged]==[k for k in new if k in unchanged]
    for path in sorted(Path('public/feeds').glob('*.xml')):
        a=feed_items(path); b=feed_items(root/'public/feeds'/path.name)
        added=set(b)-set(a); removed=set(a)-set(b)
        allowed_new = set(expected)
        if path.name == 'verified-issued.xml':
            allowed_new.update(verified_issued)
            for key in added & verified_issued.keys():
                row = ET.fromstring(b[key])
                official = verified_issued[key]
                assert row.findtext('link') == official.source_url, (path.name, key)
                assert row.findtext('description').endswith(
                    f' | Official issue date: {official.issued_date}'), (path.name, key)
        assert added <= allowed_new and len(removed) <= len(added)
        if removed: assert len(b)==200
        for key in set(a) & set(b):
            if a[key] == b[key]:
                continue
            prior = ET.fromstring(a[key])
            description = prior.find('description')
            assert key in verified_issued and description.text.startswith('Stage unknown | '), (path.name, key)
            description.text = (description.text.replace('Stage unknown | ', 'Issued | ', 1)
                                + f' | Official issue date: {verified_issued[key].issued_date}')
            assert ET.tostring(prior, encoding='unicode') == b[key], (path.name, key)
        assert [k for k in a if k in b]==[k for k in b if k in a]

def main(source):
    payload=json.loads(Path(source).read_text())
    result=parse_batch(payload)
    # Run the real entrypoint using captured official report evidence through
    # the identical subprocess interface, without another network request.
    # The production entrypoint can also acquire live; acquisition was just tested.
    import os
    import subprocess
    from idaho_permits.collectors import eagle_reports
    with patch.dict(os.environ,{"EAGLE_REPORT_FALLBACK":"1"}):
        def captured(command,**kwargs):
            assert command[1]==str(eagle_reports.SCRIPT) and command[2]=='--output'
            Path(command[3]).write_bytes(Path(source).read_bytes())
            return subprocess.CompletedProcess(command,0,"","")
        with patch.object(eagle_reports.subprocess,"run",side_effect=captured):
            through_entry=EaglePermitCollector().collect()
    assert [p.to_dict() for p in through_entry.permits]==[p.to_dict() for p in result.permits]
    assert through_entry.status==result.status and through_entry.latest_issued_date==result.latest_issued_date
    before=ledger(Path("data/permits.json"))
    oldpub=public(Path("public/data/permits.json"))
    expected={p.key:p.to_dict() for p in result.permits if p.key not in before}
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        shutil.copytree("data",root/"data")
        shutil.copytree("public",root/"public")
        with patch.dict("os.environ",{"EAGLE_REPORT_FALLBACK":"1"}),patch.object(pipeline,"COLLECTORS",[EaglePermitCollector()]),patch("idaho_permits.collectors.eagle_reports.collect_reports",return_value=result):
            first=pipeline.run(root)
            after=ledger(root/"data/permits.json")
            published=public(root/"public/data/permits.json")
            compare_outputs(root,expected,{p.key: p for p in result.permits})
            data = root / "public" / "data"
            progress = json.loads((data / "scout-eagle-issue-ids.json").read_text(encoding="utf-8"))
            expected_progress = {(p.permit_number, "building_permit", p.issued_date) for p in result.permits}
            actual_progress = set(map(tuple, progress["rows"]))
            assert expected_progress <= actual_progress and len(actual_progress) == len(progress["rows"])
            with (data / "scout-eagle-issue-ids.csv").open(encoding="utf-8", newline="") as stream:
                assert list(csv.reader(stream)) == [progress["fields"], *progress["rows"]]
            health = json.loads((data / "sources.json").read_text(encoding="utf-8"))
            eagle, = [row for row in health["source_health"] if row["issuer"] == "Eagle"]
            assert eagle["latest_official_record_date"] == result.latest_issued_date
            if not result.progress_complete:
                assert eagle["status"] == "partial"
            first_feeds={p.name:feed_items(p) for p in (root/"public/feeds").glob("*.xml")}
            second=pipeline.run(root)
            assert first_feeds=={p.name:feed_items(p) for p in (root/"public/feeds").glob("*.xml")}
            repeated=ledger(root/"data/permits.json")
            repeat_progress = json.loads((data / "scout-eagle-issue-ids.json").read_text(encoding="utf-8"))
            assert repeat_progress["rows"] == progress["rows"]
        with patch.dict("os.environ", {"EAGLE_REPORT_FALLBACK": "1"}), patch.object(
                pipeline, "COLLECTORS", [EaglePermitCollector()]), patch(
                "idaho_permits.collectors.eagle_reports.collect_reports", side_effect=RuntimeError("simulated failure")):
            pipeline.run(root)
            retained = json.loads((data / "scout-eagle-issue-ids.json").read_text(encoding="utf-8"))
            failed_health = json.loads((data / "sources.json").read_text(encoding="utf-8"))
            failed, = [row for row in failed_health["source_health"] if row["issuer"] == "Eagle"]
            assert retained["rows"] == progress["rows"] and failed["status"] == "failed"
            assert failed["latest_official_record_date"] == result.latest_issued_date
        assert before.keys()<=after.keys()
        assert set(after)-set(before)==set(expected)
        assert set(published)==set(oldpub)|set(expected)
        assert all(stable(before[k])==stable(after[k]) for k in before)
        assert all(stable(oldpub[k])==stable(published[k]) for k in oldpub)
        assert all(stable(after[k])==stable(repeated[k]) for k in after)
        assert len(after)==len(repeated)
        assert first["sources"][0]["latest_issued_date"]==result.latest_issued_date
        assert all(published[k]["source_url"]==v["source_url"] and published[k]["issued_date"]==v["issued_date"] for k,v in expected.items())
        print(json.dumps({"history_before":len(before),"history_after":len(after),"published_before":len(oldpub),"published_after":len(published),"added":len(expected),"qualifying_by_type":dict(Counter(v["classification"] for v in expected.values())),"new_valuation":sum(v["valuation"] for v in expected.values()),"already_existing":len(result.permits)-len(expected),"latest_issued":result.latest_issued_date,"status":result.status,"preserved":len(before),"repeat_no_duplicate":True,"eagle_progress_controls":len(expected_progress),"failed_progress_retained":True,"production_writes":0}))
if __name__=="__main__":
    main(sys.argv[1])
