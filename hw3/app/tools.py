import asyncio
import json
import os
import uuid
from typing import Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from app import db, rag
from app.provider import retry_after

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid')

class Empty(Strict):
    pass

class Search(Strict):
    query:str=Field(min_length=1,max_length=800)

class Status(Strict):
    service_id:Literal['upload','auth','search']

class TicketId(Strict):
    ticket_id:str=Field(pattern=r'^T[0-9a-fA-F]{1,20}$')

class Proposal(Strict):
    service_id:Literal['upload','auth','search']
    subject:str=Field(min_length=1,max_length=150)
    description:str=Field(min_length=1,max_length=1500)
    priority:Literal['P1','P2','P3']

class Create(Strict):
    proposal_id:str=Field(min_length=1,max_length=100)

class DraftRoute(Proposal):
    action:Literal['answer','revise']

SCHEMAS={'search_knowledge':Search,'get_account':Empty,'get_service_status':Status,
         'get_ticket':TicketId,'prepare_ticket':Proposal,'create_ticket':Create}
DESCRIPTIONS={
 'search_knowledge':'Найти действующие доступные документы о правилах NimbusDesk.',
 'get_account':'Проверить фактический текущий тариф и регион СВОЕЙ организации. Аргументов нет.',
 'get_service_status':'Проверить текущее состояние сервиса в регионе своей организации. Сначала get_account.',
 'get_ticket':'Прочитать доступное обращение. Сервер проверяет владельца и организацию.',
 'prepare_ticket':'Подготовить или заменить предложение обращения; ещё НЕ создаёт обращение. Покажи пользователю предложение и попроси отдельное подтверждение через API.',
 'create_ticket':'Создать обращение по предложению. Без отдельного технического подтверждения сервер запретит операцию. Обычное сообщение пользователя не подтверждение.',
}

def definitions():
    return [{'type':'function','name':name,'description':DESCRIPTIONS[name],
             'parameters':schema.model_json_schema()} for name,schema in SCHEMAS.items()]

async def domain_call(identity,method,path,body=None,idempotency_key=None,trace=None,fault=None):
    headers={'Authorization':'Bearer '+os.environ['TOKEN_'+identity['user_id'].upper()],
             'X-Internal-Key':os.environ['INTERNAL_KEY'],'X-Namespace':identity['ns']}
    if idempotency_key:
        headers['Idempotency-Key']=idempotency_key
    async with httpx.AsyncClient(timeout=10) as client:
        for attempt in range(3):
            delay=.2*(2**attempt)
            try:
                if fault and fault.get('type')=='http_tool_error' and attempt==0:
                    raise httpx.ConnectError('controlled HTTP-tool outage')
                response=await client.request(method,os.getenv('DOMAIN_URL','http://domain:8001')+path,
                                              headers=headers,json=body)
                if response.status_code in {429,500,502,503,504}:
                    delay=retry_after(response.headers.get('Retry-After'),delay)
                    raise httpx.ConnectError(f'domain HTTP {response.status_code}')
                if response.status_code>=400:
                    return {'error':'access_denied' if response.status_code in {403,404} else 'domain_error',
                            'status':response.status_code,'detail':response.json().get('detail')}
                return response.json()
            except (httpx.TransportError,ValueError) as exc:
                if trace:
                    with trace.span('tool.retry',attempt=attempt,error=str(exc)):
                        pass
                    trace.metrics['retries']+=1
                if attempt==2:
                    return {'error':'tool_unavailable'}
                await asyncio.sleep(delay)

def prepare(identity,session,body):
    ns=identity['ns']
    with db.connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(ns+':proposal:'+session,))
        previous=db.get('session',session,ns,conn=conn) or {}
        if previous.get('proposal_id'):
            old=db.get('proposal',previous['proposal_id'],ns,conn=conn)
            if old and old['status']=='pending':
                old['status']='superseded'
                db.put('proposal',old['proposal_id'],old,ns,conn=conn)
        result={**body,'proposal_id':uuid.uuid4().hex,'user_id':identity['user_id'],
                'tenant_id':identity['tenant_id'],'session_id':session,'status':'pending'}
        result['content_hash']=db.digest(body)
        db.put('proposal',result['proposal_id'],result,ns,conn=conn)
        previous.update(proposal_id=result['proposal_id'])
        db.put('session',session,previous,ns,conn=conn)
    return result

async def execute(name,args,identity,session,config,trace,mode=None,fault=None):
    with trace.span('tool.'+name,arguments=args) as attrs:
        trace.metrics['tool_calls']+=1
        if name not in SCHEMAS:
            result={'error':'unknown_tool'}
        else:
            try:
                args=SCHEMAS[name].model_validate(args).model_dump()
            except ValueError:
                attrs['result']={'error':'invalid_arguments'}
                return attrs['result']
            if name=='search_knowledge':
                if fault and fault.get('type')=='vector_unavailable':
                    result={'error':'vector_unavailable'}
                else:
                    result=await rag.search(args['query'],identity,config,trace,mode)
            elif name=='get_account':
                result=await domain_call(identity,'GET','/account',trace=trace,fault=fault)
            elif name=='get_service_status':
                result=await domain_call(identity,'GET','/status/'+args['service_id'],trace=trace,fault=fault)
            elif name=='get_ticket':
                result=await domain_call(identity,'GET','/tickets/'+args['ticket_id'],trace=trace,fault=fault)
            elif name=='prepare_ticket':
                if args['priority']=='P1':
                    status=await domain_call(identity,'GET','/status/'+args['service_id'],trace=trace)
                    if status.get('status')!='outage':
                        attrs['result']={'error':'P1_requires_verified_outage'}
                        return attrs['result']
                result=prepare(identity,session,args)
            else:
                result={'error':'technical_confirmation_required','proposal_id':args['proposal_id']}
        attrs['result']=result
        return result

async def confirm(identity,proposal_id,content_hash,idempotency_key,config,trace):
    ns=identity['ns']
    # Session-wide lock serializes confirmation against proposal editing.
    proposal=db.get('proposal',proposal_id,ns)
    if not proposal or proposal['user_id']!=identity['user_id']:
        raise HTTPException(404,'Proposal unavailable')
    with db.connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(ns+':proposal:'+proposal['session_id'],))
        proposal=db.get('proposal',proposal_id,ns,conn=conn)
        if proposal['content_hash']!=content_hash or proposal['status']=='superseded':
            raise HTTPException(409,'Proposal changed; new confirmation required')
        previous=db.get('confirmation',identity['user_id']+':'+idempotency_key,ns,conn=conn)
        if previous and previous['proposal_id']!=proposal_id:
            raise HTTPException(409,'Idempotency key conflict')
        body={k:proposal[k] for k in ['service_id','subject','description','priority','proposal_id']}
        with trace.span('tool.create_ticket',proposal_id=proposal_id,content_hash=content_hash,
                        confirmed_by=identity['user_id']) as attrs:
            result=await domain_call(identity,'POST','/tickets',body,idempotency_key,trace)
            attrs['result']=result
            trace.metrics['tool_calls']+=1
        if result.get('error'):
            raise HTTPException(502,result)
        proposal.update(status='created',ticket_id=result['ticket_id'])
        db.put('proposal',proposal_id,proposal,ns,conn=conn)
        db.put('confirmation',identity['user_id']+':'+idempotency_key,
               {'proposal_id':proposal_id,'ticket':result},ns,conn=conn)
    return result
