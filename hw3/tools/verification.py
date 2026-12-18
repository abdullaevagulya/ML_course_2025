"""Non-destructive persistence, index rebuild, telemetry and seed verification."""
import asyncio
import json
import os
import uuid
import httpx
from app import db, rag
from app.security import IDENTITIES
from app.telemetry import Trace

async def main():
    out={}
    before={'chunks':len(db.query('SELECT document_id,version,chunk_id FROM agent.chunks')),
            'tickets':db.objects('ticket','live','domain'),
            'memory':db.objects('memory','live')}
    await rag.seed()
    after={'chunks':len(db.query('SELECT document_id,version,chunk_id FROM agent.chunks')),
           'tickets':db.objects('ticket','live','domain'),
           'memory':db.objects('memory','live')}
    out['seed_idempotent']=before==after
    out['before']=before
    out['after']=after
    ns='rebuild-'+uuid.uuid4().hex[:8]
    ident={**IDENTITIES['alice'],'ns':ns}
    await rag.memory_write(ident,'os','Linux',mode='mock')
    await rag.memory_write(ident,'deleted','PRIVATE-MEMORY-593',mode='mock')
    await rag.memory_write(ident,'deleted',delete=True,stale=True)
    db.query('DELETE FROM agent.memory_vectors WHERE ns=%s',(ns,))
    from app.provider import embedding
    for body in db.objects('memory',ns):
        if not body['deleted']:
            vector=await embedding(body['id']+': '+body['value'],'doc','mock')
            db.query('INSERT INTO agent.memory_vectors VALUES(%s,%s,%s,%s,%s::vector)',
                     (ns,body['user_id'],body['id'],body['version'],json.dumps(vector)))
    trace=Trace(ident,db.config(),uuid.uuid4().hex)
    found=await rag.memory_search('ОС',ident,trace,'mock')
    out['memory_rebuild']={'result':found,'no_deleted':not any(m['id']=='deleted' for m in found)}
    async with httpx.AsyncClient(timeout=10) as client:
        out['health']=(await client.get('http://app:8000/health')).json()
        response=await client.get('http://jaeger:16686/api/services')
        out['jaeger_services']=response.json()
    out['persistent_traces']=db.query("SELECT count(*) AS count FROM agent.objects WHERE kind='trace'")[0]['count']
    path=db.ROOT/'artifacts/verification.json'
    path.write_text(json.dumps(out,ensure_ascii=False,indent=2))
    assert out['seed_idempotent'] and out['memory_rebuild']['no_deleted']
    assert 'nimbus-agent' in out['jaeger_services']['data']
    print('Seed, memory rebuild and Jaeger verification passed:',path)

if __name__=='__main__':
    asyncio.run(main())
