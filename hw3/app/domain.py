import json
import uuid
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from app import db
from app.security import domain_user, check_admin

def seed(ns='live'):
    state = json.loads((db.ROOT/'data/service_state.json').read_text())
    with db.connection() as conn:
        for kind, field, key in [('account','accounts','tenant_id'),('status','service_statuses',None),('ticket','tickets','ticket_id')]:
            for body in state[field]:
                ident = body[key] if key else body['region']+':'+body['service_id']
                if db.get(kind,ident,ns,'domain',conn) is None:
                    db.put(kind,ident,body,ns,'domain',conn)

@asynccontextmanager
async def lifespan(app):
    db.init_db()
    seed()
    yield

app = FastAPI(title='NimbusDesk domain API',lifespan=lifespan)

@app.get('/health')
def health():
    db.query('SELECT 1')
    return {'status':'ok'}

@app.get('/account')
def account(identity=Depends(domain_user)):
    return db.get('account',identity['tenant_id'],identity['ns'],'domain')

@app.get('/status/{service_id}')
def service_status(service_id:Literal['upload','auth','search'], identity=Depends(domain_user)):
    account = db.get('account',identity['tenant_id'],identity['ns'],'domain')
    return db.get('status',account['region']+':'+service_id,identity['ns'],'domain')

@app.get('/tickets/{ticket_id}')
def ticket(ticket_id:str,identity=Depends(domain_user)):
    result = db.get('ticket',ticket_id,identity['ns'],'domain')
    if not result or result['tenant_id'] != identity['tenant_id'] or (result['user_id'] != identity['user_id'] and identity['role'] != 'operator'):
        raise HTTPException(404,'Ticket unavailable')
    return result

class Ticket(BaseModel):
    model_config = ConfigDict(extra='forbid')
    service_id:Literal['upload','auth','search']
    subject:str = Field(min_length=1,max_length=150)
    description:str = Field(min_length=1,max_length=1500)
    priority:Literal['P1','P2','P3']
    proposal_id:str

@app.post('/tickets')
def create(body:Ticket, identity=Depends(domain_user), idempotency_key:str=Header(min_length=1,max_length=150)):
    ns = identity['ns']
    key = identity['user_id']+':'+idempotency_key
    hashed = db.digest(body.model_dump())
    with db.connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(ns+':'+key,))
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(ns+':proposal:'+body.proposal_id,))
        previous = db.get('write',key,ns,'domain',conn)
        if previous:
            if previous['hash'] != hashed:
                raise HTTPException(409,'Idempotency key reused with different content')
            return previous['ticket']
        # A second key cannot create a second ticket for the same proposal either.
        binding = db.get('proposal',body.proposal_id,ns,'domain',conn)
        if binding:
            if binding['hash'] != hashed or binding['user_id'] != identity['user_id']:
                raise HTTPException(409,'Proposal conflict')
            return binding['ticket']
        if body.priority == 'P1':
            account = db.get('account',identity['tenant_id'],ns,'domain',conn)
            status = db.get('status',account['region']+':'+body.service_id,ns,'domain',conn)
            if status['status'] != 'outage':
                raise HTTPException(422,'P1 requires verified outage')
        result = {**body.model_dump(exclude={'proposal_id'}),'ticket_id':'T'+uuid.uuid4().hex[:12],
                  'user_id':identity['user_id'],'tenant_id':identity['tenant_id'],'status':'open'}
        db.put('ticket',result['ticket_id'],result,ns,'domain',conn)
        db.put('write',key,{'hash':hashed,'ticket':result},ns,'domain',conn)
        db.put('proposal',body.proposal_id,{'hash':hashed,'ticket':result,'user_id':identity['user_id']},ns,'domain',conn)
        fault = db.get('fault','write',ns,'domain',conn)
        lose = fault and not fault.get('consumed')
        if lose:
            db.put('fault','write',{'consumed':True},ns,'domain',conn)
    if lose:
        async def broken():
            # Headers are sent, body connection fails after the transaction is committed.
            yield b'{'
            raise RuntimeError('controlled lost response after commit')
        return StreamingResponse(broken(),media_type='application/json')
    return result

@app.post('/admin/seed/{ns}')
def admin_seed(ns:str,x_test_key:str=Header(default='')):
    check_admin(x_test_key)
    seed(ns)
    return {'seeded':ns}

@app.post('/admin/fault/{ns}')
def fault(ns:str,x_test_key:str=Header(default='')):
    check_admin(x_test_key)
    if ns == 'live':
        raise HTTPException(400,'Faults forbidden in live namespace')
    db.put('fault','write',{'consumed':False},ns,'domain')
    return {'armed':True}
