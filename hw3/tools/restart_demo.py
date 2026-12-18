"""Run on host. Demonstrate real container restart and configuration rollback."""
import json
import pathlib
import subprocess
import time
import urllib.request
import uuid

ROOT=pathlib.Path(__file__).resolve().parents[1]
env=dict(line.split('=',1) for line in (ROOT/'.env').read_text().splitlines() if '=' in line)
ns='restart-'+uuid.uuid4().hex[:10]
headers={'Authorization':'Bearer '+env['TOKEN_ALICE'],'X-Test-Key':env['TEST_KEY'],
         'X-Test-Namespace':ns,'Content-Type':'application/json'}

def request(path,body=None,method=None):
    req=urllib.request.Request('http://127.0.0.1:8083'+path,
        data=json.dumps(body).encode() if body is not None else None,headers=headers,method=method)
    with urllib.request.urlopen(req,timeout=100) as response:
        text=response.read().decode()
    if path=='/chat':
        return [{'type':record.splitlines()[0][7:],'data':json.loads(record.splitlines()[1][6:])}
                for record in text.split('\n\n') if record.strip()]
    return json.loads(text)

def restart():
    subprocess.run(['docker','compose','restart','app'],cwd=ROOT,check=True,capture_output=True)
    for i in range(30):
        try:
            return request('/health')
        except Exception:
            time.sleep(.5)
    raise RuntimeError('Application did not recover after restart')

original=(ROOT/'configs/active.txt').read_text()
results={'namespace':ns,'switches':[], 'source':json.loads((ROOT/'artifacts/test-manifest.json').read_text())['source']}
try:
    request('/admin/sandbox/'+ns,{'mode':'mock'})
    # Deterministic demo isolates restart semantics from paid model behavior.
    request('/memory/preference',{'value':'Linux'},'PUT')
    before=request('/chat',{'text':'Привет','session_id':'persistent','idempotency_key':'before'})
    results['before']=before
    for config in ['baseline','candidate','baseline']:
        (ROOT/'configs/active.txt').write_text(config+'\n')
        health=restart()
        session=request('/sessions/persistent')
        memories=request('/memory')
        events=request('/chat',{'text':'Привет','session_id':'persistent','idempotency_key':uuid.uuid4().hex})
        meta=next(e['data'] for e in events if e['type']=='meta')
        results['switches'].append({'requested':config,'actual':meta['config'],
            'history_message_count':len(session['messages']),'memories':memories,'health':health})
    assert [s['actual'] for s in results['switches']]==['baseline','candidate','baseline']
    assert all(s['memories'][0]['value']=='Linux' for s in results['switches'])
    assert [s['history_message_count'] for s in results['switches']]==[2,4,6]
finally:
    (ROOT/'configs/active.txt').write_text(original)
    restart()
out=ROOT/'artifacts/demo/restart-rollback.json'
out.parent.mkdir(parents=True,exist_ok=True)
out.write_text(json.dumps(results,ensure_ascii=False,indent=2))
print('Restart and rollback passed:',out)
