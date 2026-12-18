"""Create a credential-free submission archive, checking local secrets by exact value."""
import json
from pathlib import Path
import zipfile

root=Path(__file__).resolve().parents[1]
values=dict(line.split('=',1) for line in (root/'.env').read_text().splitlines() if '=' in line) if (root/'.env').exists() else {}
secrets=[v for k,v in values.items() if k.startswith('TOKEN_') or k in {'YANDEX_API_KEY','DB_PASSWORD','TEST_KEY','INTERNAL_KEY'}]
files=[]
leaks=[]
for path in root.rglob('*'):
    if not path.is_file():
        continue
    rel=path.relative_to(root)
    if any(part in {'.git','.venv','__pycache__','.pytest_cache','private'} for part in rel.parts):
        continue
    if path.name=='.env' or (path.name.startswith('api_') and path.suffix=='.txt') or path.name=='submission-check.json':
        continue
    if any(secret.encode() in path.read_bytes() for secret in secrets if secret):
        leaks.append(str(rel))
    files.append((path,rel))
checks={'secret_scan_passed':not leaks,'files_scanned':len(files),'leak_paths':leaks,
        'private_env_mode':oct((root/'.env').stat().st_mode & 0o777) if (root/'.env').exists() else None}
import hashlib
for path in (root/'artifacts/reviews').glob('*.json'):
    row=json.loads(path.read_text())
    assert hashlib.sha256((root/row['source']).read_bytes()).hexdigest()==row['source_sha256']
checks['review_source_hashes_verified']=True
check_path=root/'artifacts/submission-check.json'
check_path.write_text(json.dumps(checks,indent=2))
assert not leaks, 'Secret scan failed; archive not created'
archive=root.parent/'hw3_submission.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as output:
    for path,rel in files:
        output.write(path,Path('mlops-hw-3-base')/rel)
    output.write(check_path,'mlops-hw-3-base/artifacts/submission-check.json')
print('Created',archive,'bytes:',archive.stat().st_size,'secret scan passed')
