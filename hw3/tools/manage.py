import argparse
import asyncio
import json
import os
from pathlib import Path
import uuid

import httpx
from app import db, rag
from app.provider import Provider
from app.security import IDENTITIES
from app.telemetry import Trace

async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=['seed','health','health-llm','reindex-memory','export','switch'])
    parser.add_argument('--config',choices=['baseline','candidate'],default='baseline')
    args=parser.parse_args()
    db.init_db()
    if args.command=='seed':
        async with httpx.AsyncClient(timeout=10) as client:
            response=await client.post('http://domain:8001/admin/seed/live',headers={'X-Test-Key':os.environ['TEST_KEY']})
            response.raise_for_status()
        print({'indexed_documents':await rag.seed()})
    elif args.command=='health':
        async with httpx.AsyncClient(timeout=10) as client:
            response=await client.get('http://app:8000/health')
            print(json.dumps(response.json(),ensure_ascii=False,indent=2))
            if response.json()['status']!='ok':
                raise SystemExit(1)
    elif args.command=='health-llm':
        trace=Trace({**IDENTITIES['alice'],'ns':'health'},db.config(),uuid.uuid4().hex)
        try:
            async for item in Provider(db.config(),trace).generate(
                [{'role':'user','content':'Ответь: готово'}],[], 'Отвечай одним словом.'):
                if item['type']=='text':
                    print(item['text'],end='',flush=True)
            await trace.finish('completed')
            print('\nLLM available; cost RUB:',trace.metrics['cost_rub'])
        except Exception:
            await trace.finish('error')
            raise
    elif args.command=='reindex-memory':
        count=0
        for row in db.query("SELECT ns,body FROM agent.objects WHERE kind='memory'"):
            body=row['body']
            if body['deleted']:
                db.query('DELETE FROM agent.memory_vectors WHERE ns=%s AND owner=%s AND id=%s',
                         (row['ns'],body['user_id'],body['id']))
            else:
                vector=await __import__('app.provider',fromlist=['embedding']).embedding(body['id']+': '+body['value'],'doc')
                db.query('''INSERT INTO agent.memory_vectors VALUES(%s,%s,%s,%s,%s::vector)
                    ON CONFLICT(ns,owner,id) DO UPDATE SET version=EXCLUDED.version,embedding=EXCLUDED.embedding''',
                    (row['ns'],body['user_id'],body['id'],body['version'],json.dumps(vector)))
                count+=1
        print({'rebuilt':count})
    elif args.command=='switch':
        (db.ROOT/'configs/active.txt').write_text(args.config+'\n')
        print({'active':args.config})
    elif args.command=='export':
        out=db.ROOT/'artifacts/traces'
        out.mkdir(parents=True,exist_ok=True)
        count=0
        for row in db.query("SELECT body FROM agent.objects WHERE kind='trace'"):
            body=row['body']
            # Test snapshots are explicitly marked. No bearer credentials are present.
            (out/(body['trace_id']+'.json')).write_text(json.dumps(body,ensure_ascii=False,indent=2))
            count+=1
        print({'exported':count,'directory':str(out)})
        usage=[{'namespace':r['ns'],**r['body']} for r in db.query("SELECT ns,body FROM agent.objects WHERE kind='embedding_usage' ORDER BY updated")]
        (db.ROOT/'artifacts/embedding-usage.json').write_text(json.dumps(usage,ensure_ascii=False,indent=2))

if __name__=='__main__':
    asyncio.run(main())
