import argparse
import subprocess
import sys
from app import db

parser=argparse.ArgumentParser()
parser.add_argument('--config',choices=['baseline','candidate'],default='baseline')
args=parser.parse_args()
out=db.ROOT/'artifacts/logs'
out.mkdir(parents=True,exist_ok=True)
for concurrency in [1,4,8]:
    print('Starting load concurrency',concurrency,flush=True)
    with (out/f'load-{args.config}-{concurrency}.log').open('w') as stream:
        subprocess.run([sys.executable,'-m','tools.load','--config',args.config,
                        '--concurrency',str(concurrency)],stdout=stream,stderr=subprocess.STDOUT,check=True)
    print('Finished load concurrency',concurrency,flush=True)
