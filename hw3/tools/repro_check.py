"""Fresh source copy + fresh Docker volumes; never touch the running project volumes."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

root=Path(__file__).resolve().parents[1]
temp=Path(tempfile.mkdtemp(prefix='hw3-repro-',dir='/private/tmp'))
env={**os.environ,'APP_PORT':'18083','TRACE_PORT':'16687'}
project='nimbus-hw3-repro'
log=root/'artifacts/repro-check.log'
result={'project':project,'fresh_volumes':True,'paid_model_calls':False,'steps':[]}
try:
    shutil.copytree(root,temp/'src',ignore=shutil.ignore_patterns('.git','.env','.venv','artifacts','__pycache__','.pytest_cache'))
    target=temp/'src'
    shutil.copy2(root/'.env',target/'.env')
    os.chmod(target/'.env',0o600)
    with log.open('w') as stream:
        def run(*args):
            command=['docker','compose','-p',project,*args]
            process=subprocess.run(command,cwd=target,env=env,stdout=stream,stderr=subprocess.STDOUT)
            result['steps'].append({'command':args,'exit_code':process.returncode})
            stream.flush()
            if process.returncode:
                raise RuntimeError(f'Reproduction step failed: {args}')
        run('up','-d','--build','--wait')
        run('exec','-T','app','python','-m','pytest','-q','tests')
        run('exec','-T','app','python','-c',
            "import asyncio; from app import rag; print(asyncio.run(rag.seed('mock'))); print(asyncio.run(rag.seed('mock')))")
        run('down')
        run('up','-d','--wait')
        run('exec','-T','app','python','-c',
            "from app import db; print(db.query('SELECT count(*) AS count FROM agent.chunks')); assert db.query('SELECT count(*) AS count FROM agent.chunks')[0]['count']==27")
    result['passed']=True
except Exception as exc:
    result['passed']=False
    result['error']=str(exc)
finally:
    with log.open('a') as stream:
        subprocess.run(['docker','compose','-p',project,'down','-v'],cwd=temp/'src',env=env,stdout=stream,stderr=subprocess.STDOUT)
    # Only the temporary directory created by this invocation is removed.
    shutil.rmtree(temp)
    (root/'artifacts/repro-check.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps(result,ensure_ascii=False,indent=2))
raise SystemExit(0 if result['passed'] else 1)
