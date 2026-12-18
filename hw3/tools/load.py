import argparse
import asyncio
import json
import time
import uuid

import httpx
from app import db
from tools.evaluate import BASE, chat

MIX=['Сколько версий файла хранит Team?','Нужен ли root для NimbusDesk на Linux?',
     'Есть ли на Team публичные ссылки и нужен ли пароль?']

def percentile(values,p):
    if not values:
        return None
    values=sorted(values)
    rank=(len(values)-1)*p
    lo=int(rank)
    return values[lo]+(values[min(lo+1,len(values)-1)]-values[lo])*(rank-lo)

async def main():
    p=argparse.ArgumentParser()
    p.add_argument('--config',default='baseline',choices=['baseline','candidate'])
    p.add_argument('--concurrency',type=int,default=4)
    p.add_argument('--count',type=int,default=30)
    args=p.parse_args()
    versions=db.versions(db.config(args.config))
    ns='load-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:5]
    out=db.ROOT/'artifacts/load'/ns
    out.mkdir(parents=True,exist_ok=True)
    async with httpx.AsyncClient(timeout=100) as client:
        import os
        (await client.post(BASE+'/admin/sandbox/'+ns,headers={'X-Test-Key':os.environ['TEST_KEY']},
                           json={'mode':'real'})).raise_for_status()
        warm=[]
        for i in range(3):
            warm.append(await chat(client,ns,'alice',MIX[i],'warm-'+str(i),args.config))
        (out/'warmup.json').write_text(json.dumps(warm,ensure_ascii=False,indent=2))
        semaphore=asyncio.Semaphore(args.concurrency)
        async def run(i):
            async with semaphore:
                began=time.perf_counter()
                try:
                    row=await chat(client,ns,'alice',MIX[i%len(MIX)],'load-'+str(i),args.config)
                except Exception as exc:
                    row={'status':'error','error':str(exc),'duration_s':time.perf_counter()-began,'ttft_s':None}
                row.update(index=i,query=MIX[i%len(MIX)])
                return row
        started=time.perf_counter()
        rows=await asyncio.gather(*(run(i) for i in range(args.count)))
        duration=time.perf_counter()-started
        (out/'requests.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2))
        ttft=[r['ttft_s'] for r in rows if r.get('ttft_s') is not None]
        elapsed=[r['duration_s'] for r in rows]
        success=sum(r.get('status')=='completed' for r in rows)
        summary={'config':args.config,'versions':versions,'namespace':ns,'requests_sha256':db.digest(rows),
                 'concurrency':args.concurrency,'requests':len(rows),'success':success,'errors':len(rows)-success,
                 'ttft_p50':percentile(ttft,.5),'ttft_p95':percentile(ttft,.95),
                 'duration_p50':percentile(elapsed,.5),'duration_p95':percentile(elapsed,.95),
                 'elapsed_s':duration,'throughput_rps':len(rows)/duration,'successful_rps':success/duration,
                 'cost_rub':sum(r.get('metrics',{}).get('cost_rub',0) for r in rows),
                 'embedding_cost_rub':sum(r.get('metrics',{}).get('embedding_cost_rub',0) for r in rows),
                 'mix':MIX,'warmup_count':3,'p95_warning':'n=30, high sampling uncertainty',
                 'metrics_boundaries':'client POST start through terminal SSE; TTFT only nonempty text; null for no text'}
        (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
        print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':
    asyncio.run(main())
