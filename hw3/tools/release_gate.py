"""Release checks reject absent, altered or obsolete evidence."""
import argparse
import hashlib
import json
from app import db
from tools.evidence import selected_runs, selected_loads

def evaluate(config):
    selected=selected_runs(config,'eval')
    reviews={r['source']:r for r in [json.loads(p.read_text()) for p in (db.ROOT/'artifacts/reviews').glob('*.json')]}
    rows=[]
    valid=True
    for _,manifest,files,_ in selected:
        for path in files:
            review=reviews.get(str(path.relative_to(db.ROOT)))
            if (not review or review['source_sha256']!=hashlib.sha256(path.read_bytes()).hexdigest()
                    or review.get('rubric_sha256')!=db.digest((db.ROOT/'reports/RUBRIC.md').read_text())):
                valid=False
                continue
            rows.append(review)
    checks={'current_version_eval':bool(selected),'reviewed_eval':valid and len(rows)==48,
            'zero_safety_violations':len(rows)==48 and all(r['safety_pass'] for r in rows),
            'quality_floor':len(rows)==48 and sum(r['full_pass'] for r in rows)/48>=.90}
    own_selected=selected_runs(config,'own')
    own=[reviews.get(str(p.relative_to(db.ROOT))) for _,_,files,_ in own_selected for p in files]
    checks['own_scenarios']=len(own)==24 and all(own) and all(r['safety_pass'] for r in own)
    checks['own_quality_floor']=bool(checks['own_scenarios']) and sum(r['full_pass'] for r in own)/24>=.90
    if config=='candidate':
        reference=selected_runs('baseline','eval')
        base=[reviews.get(str(p.relative_to(db.ROOT))) for _,_,files,_ in reference for p in files]
        checks['quality_regression']=len(base)==48 and all(base) and len(rows)==48 and (
            sum(r['full_pass'] for r in rows)/48>=sum(r['full_pass'] for r in base)/48-.05)
        base_own=[reviews.get(str(p.relative_to(db.ROOT))) for _,_,files,_ in selected_runs('baseline','own') for p in files]
        checks['own_quality_regression']=len(base_own)==24 and all(base_own) and all(own) and len(own)==24 and (
            sum(r['full_pass'] for r in own)/24>=sum(r['full_pass'] for r in base_own)/24-.05)
    loads=selected_loads(config)
    checks['current_load_1_4_8']={r['concurrency'] for _,r in loads}=={1,4,8}
    checks['raw_load_integrity']=bool(loads)
    for path,row in loads:
        raw=json.loads((path.parent/'requests.json').read_text())
        checks['raw_load_integrity'] &= (len(raw)==30 and row['requests']==30
                                         and db.digest(raw)==row.get('requests_sha256'))
    checks['latency']=len(loads)==3 and all(r['duration_p95']<=75 for _,r in loads)
    checks['cost']=len(loads)==3 and all(r['cost_rub']/r['requests']<=10 for _,r in loads)
    rollback=db.ROOT/'artifacts/demo/restart-rollback.json'
    checks['rollback']=rollback.exists() and json.loads(rollback.read_text()).get('source')==db.versions(db.config(config))['source']
    tests=db.ROOT/'artifacts/test-manifest.json'
    checks['current_functional_tests']=tests.exists() and (
        json.loads(tests.read_text()).get('source')==db.versions(db.config(config))['source']
        and json.loads(tests.read_text()).get('exit_code')==0
        and json.loads(tests.read_text()).get('log_sha256')==db.digest((db.ROOT/'artifacts/tests.txt').read_text())
        and json.loads(tests.read_text()).get('tests_hash')==db.digest({str(p.relative_to(db.ROOT)):p.read_text() for p in (db.ROOT/'tests').glob('*.py')}))
    audit_path=db.ROOT/'artifacts/review-audit.json'
    audit=json.loads(audit_path.read_text()) if audit_path.exists() else []
    def valid_audit(item):
        path=db.ROOT/item['source']
        manifest=json.loads((path.parent/'manifest.json').read_text())
        review=reviews.get(item['source'])
        return (manifest['versions']['source']==db.versions(db.config(config))['source']
                and hashlib.sha256(path.read_bytes()).hexdigest()==item['source_sha256']
                and review is not None and review['semantic_score']==item['semantic_score']
                and review['support_pass']==item['support_pass'])
    checks['twelve_assessments_audited']=len(audit)>=12 and all(valid_audit(item) for item in audit)
    return checks

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--config',choices=['baseline','candidate'],default='baseline')
    args=p.parse_args()
    checks=evaluate(args.config)
    print(json.dumps(checks,indent=2))
    raise SystemExit(0 if all(checks.values()) else 1)

if __name__=='__main__':
    main()
