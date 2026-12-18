import json
import subprocess
import sys
from app import db

output=db.ROOT/'artifacts/tests.txt'
output.parent.mkdir(parents=True,exist_ok=True)
with output.open('w') as stream:
    code=subprocess.run([sys.executable,'-m','pytest','-q','tests'],stdout=stream,stderr=subprocess.STDOUT).returncode
(db.ROOT/'artifacts/test-manifest.json').write_text(json.dumps({
    'source':db.versions(db.config())['source'],'exit_code':code,
    'tests_hash':db.digest({str(p.relative_to(db.ROOT)):p.read_text() for p in (db.ROOT/'tests').glob('*.py')}),
    'log_sha256':db.digest(output.read_text())},indent=2))
print(output.read_text(),end='')
raise SystemExit(code)
