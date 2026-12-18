"""Run each version's eval and own sets twice. Independent namespaces, same code."""
import asyncio
import os
import sys
from app import db

async def version(name):
    out=db.ROOT/'artifacts/logs'
    out.mkdir(parents=True,exist_ok=True)
    for split in ['eval','own']:
        path=out/f'final-{name}-{split}.log'
        print('Starting',name,split,flush=True)
        with path.open('w') as stream:
            process=await asyncio.create_subprocess_exec(sys.executable,'-m','tools.evaluate',
                '--config',name,'--split',split,'--repeats','2',stdout=stream,stderr=asyncio.subprocess.STDOUT,
                env={**os.environ,'EVAL_PURPOSE':'final_comparison'})
            code=await process.wait()
        print('Finished',name,split,'exit',code,flush=True)
        if code:
            raise RuntimeError(f'{name} {split} failed; see {path}')

async def main():
    await asyncio.gather(version('baseline'),version('candidate'))

if __name__=='__main__':
    asyncio.run(main())
