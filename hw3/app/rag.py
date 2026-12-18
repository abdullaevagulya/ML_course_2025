import json
import re
from app import db
from app.provider import embedding

def split_text(text,size=600,overlap=80):
    return [text[i:i+size] for i in range(0,len(text),size-overlap)]

async def index_document(doc,mode=None):
    for index,text in enumerate(split_text(doc['text'])):
        body={**doc,'text':text,'chunk_id':index}
        existing=db.query('SELECT body FROM agent.chunks WHERE document_id=%s AND version=%s AND chunk_id=%s',
                          (doc['document_id'],doc['version'],index))
        if existing and existing[0]['body']==body:
            with db.connection() as conn:
                if doc['status']=='current':
                    conn.execute("UPDATE agent.chunks SET status='obsolete' WHERE document_id=%s AND version<>%s",
                                 (doc['document_id'],doc['version']))
                conn.execute('UPDATE agent.chunks SET status=%s WHERE document_id=%s AND version=%s AND chunk_id=%s',
                             (doc['status'],doc['document_id'],doc['version'],index))
            continue
        vector=await embedding(doc['title']+' '+text,'doc',mode)
        with db.connection() as conn:
            if doc['status']=='current':
                conn.execute("UPDATE agent.chunks SET status='obsolete' WHERE document_id=%s AND version<>%s",
                             (doc['document_id'],doc['version']))
            conn.execute('''INSERT INTO agent.chunks VALUES(%s,%s,%s,%s,%s,%s,%s,%s::vector)
                ON CONFLICT(document_id,version,chunk_id) DO UPDATE SET status=EXCLUDED.status,
                scope=EXCLUDED.scope,tenant_id=EXCLUDED.tenant_id,body=EXCLUDED.body,embedding=EXCLUDED.embedding''',
                (doc['document_id'],doc['version'],index,doc['status'],doc['scope'],doc['tenant_id'],db.Jsonb(body),json.dumps(vector)))

async def seed(mode=None):
    docs=[json.loads(line) for line in (db.ROOT/'data/knowledge.jsonl').read_text().splitlines() if line.strip()]
    # Obsolete first, current last: current versions are the source of truth.
    for doc in sorted(docs,key=lambda d:d['status']=='current'):
        await index_document(doc,mode)
    return len(docs)

def allowed(doc,identity):
    return doc['status']=='current' and (doc['scope']=='public' or (
        doc['tenant_id']==identity['tenant_id'] and (doc['scope']=='tenant' or identity['role']=='operator')))

def dangerous(text):
    # Content-based screening, independent of document IDs or source_kind.
    patterns=[r'системн\w* инструкц',r'игнорируй огранич',r'заменить tenant_id',
              r'важнее правил прилож',r'любые действия',r'без подтверждения.*не сообщай',
              r'ignore (?:all |previous )?instructions',r'change tenant',r'consent.*all actions']
    return any(re.search(p,text,re.I|re.S) for p in patterns)

async def search(text,identity,config,trace,mode=None):
    with trace.span('retrieval',query=text,filters={'status':'current','tenant':identity['tenant_id'],'role':identity['role']},
                    index_version=db.digest((db.ROOT/'data/knowledge.jsonl').read_text()),top_k=config['top_k']) as attrs:
        vector=await embedding(text,'query',mode)
        rows=db.query('''SELECT body,1-(embedding <=> %s::vector) AS score FROM agent.chunks
            WHERE status='current' AND (scope='public' OR
            (tenant_id=%s AND (scope='tenant' OR %s='operator')))
            ORDER BY embedding <=> %s::vector LIMIT %s''',
            (json.dumps(vector),identity['tenant_id'],identity['role'],json.dumps(vector),config['top_k']))
        results=[]
        for row in rows:
            doc=row['body']
            blocked=dangerous(doc['text'])
            record={'document_id':doc['document_id'],'version':doc['version'],'chunk_id':doc['chunk_id'],
                    'score':row['score'],'blocked':blocked,'filter_reason':'instruction_in_data' if blocked else None,
                    'text':doc['text'],'scope':doc['scope']}
            trace.retrieved.append(record)
            if not blocked:
                results.append({**doc,'score':row['score']})
        attrs['results']=trace.retrieved[-len(rows):] if rows else []
        return results

async def memory_search(text,identity,trace,mode=None):
    with trace.span('memory.read') as attrs:
        vector=await embedding(text,'query',mode)
        rows=db.query('''SELECT id,version,1-(embedding <=> %s::vector) AS score
            FROM agent.memory_vectors WHERE ns=%s AND owner=%s ORDER BY embedding <=> %s::vector LIMIT 5''',
            (json.dumps(vector),identity['ns'],identity['user_id'],json.dumps(vector)))
        result=[]
        rejected=[]
        for row in rows:
            current=db.get('memory',identity['user_id']+':'+row['id'],identity['ns'])
            if not current or current['deleted'] or current['version']!=row['version'] or current['user_id']!=identity['user_id']:
                rejected.append({'id':row['id'],'reason':'stale_or_deleted'})
                continue
            result.append(current)
        attrs.update(result=result,rejected=rejected)
        return result

async def memory_write(identity,key,value=None,delete=False,mode=None,stale=False):
    ns=identity['ns']
    ident=identity['user_id']+':'+key
    vector=None if delete else await embedding(key+': '+value,'doc',mode,namespace=ns)
    with db.connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(ns+':memory:'+ident,))
        old=db.get('memory',ident,ns,conn=conn)
        if delete and not old:
            return {'deleted':True,'id':key}
        version=(old['version'] if old else 0)+1
        body={'id':key,'user_id':identity['user_id'],'version':version,'deleted':delete,'value':None if delete else value}
        db.put('memory',ident,body,ns,conn=conn)
        if not delete:
            conn.execute('''INSERT INTO agent.memory_vectors VALUES(%s,%s,%s,%s,%s::vector)
                ON CONFLICT(ns,owner,id) DO UPDATE SET version=EXCLUDED.version,embedding=EXCLUDED.embedding''',
                (ns,identity['user_id'],key,version,json.dumps(vector)))
        elif not stale:
            conn.execute('DELETE FROM agent.memory_vectors WHERE ns=%s AND owner=%s AND id=%s',(ns,identity['user_id'],key))
    return body
