import json
import os
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar

import httpx
from app import db
from app.security import redact

active_trace=ContextVar('active_trace',default=None)

class Trace:
    def __init__(self, identity, config, request_id):
        self.id = uuid.uuid4().hex
        self.identity = identity
        self.config = config
        self.request_id = request_id
        self.started = time.time_ns()
        self.spans = []
        self.metrics = {'llm_calls':0,'input_tokens':0,'output_tokens':0,'cost_rub':0.0,
                        'retries':0,'tool_calls':0,'ttft_s':None,'status':'running',
                        'embedding_tokens':0,'embedding_cost_rub':0.0,'embedding_cache_hits':0,
                        'unknown_usage_calls':0,'cost_complete':True}
        self.context = []
        self.retrieved = []
        self.versions=db.versions(config)

    @contextmanager
    def span(self,name,**attrs):
        item = {'name':name,'id':uuid.uuid4().hex[:16],'start':time.time_ns(),
                'attributes':attrs,'status':'ok'}
        try:
            yield item['attributes']
        except BaseException as exc:
            item['status'] = 'error'
            item['attributes']['error'] = redact(str(exc))[:500]
            raise
        finally:
            item['end'] = time.time_ns()
            self.spans.append(item)

    async def finish(self,status):
        ended = time.time_ns()
        self.metrics.update(status=status,duration_s=(ended-self.started)/1e9)
        self.metrics['total_cost_rub']=self.metrics['cost_rub']+self.metrics['embedding_cost_rub']
        body = {'trace_id':self.id,'request_id':self.request_id,'user_id':self.identity['user_id'],
                'tenant_id':self.identity['tenant_id'],'namespace':self.identity['ns'],
                'config':self.config,'versions':self.versions,'metrics':self.metrics,
                'context':self.context,'retrieved':self.retrieved,'spans':self.spans}
        body = json.loads(redact(body))
        db.put('trace',self.id,body,self.identity['ns'])
        if os.getenv('OTLP_URL'):
            root_id = uuid.uuid4().hex[:16]
            spans = [{'traceId':self.id,'spanId':root_id,'name':'support.request',
                      'startTimeUnixNano':str(self.started),'endTimeUnixNano':str(ended),
                      'attributes':[{'key':'request_id','value':{'stringValue':self.request_id}},
                                    {'key':'config','value':{'stringValue':self.config['name']}},
                                    {'key':'status','value':{'stringValue':status}}]}]
            for item in self.spans:
                spans.append({'traceId':self.id,'spanId':item['id'],'parentSpanId':root_id,
                              'name':item['name'],'startTimeUnixNano':str(item['start']),
                              'endTimeUnixNano':str(item['end']),
                              'attributes':[{'key':k,'value':{'stringValue':redact(v)[:12000]}}
                                            for k,v in item['attributes'].items()],
                              'status':{'code':2 if item['status']=='error' else 1}})
            payload = {'resourceSpans':[{'resource':{'attributes':[
                {'key':'service.name','value':{'stringValue':'nimbus-agent'}}]},
                'scopeSpans':[{'scope':{'name':'hw3'},'spans':spans}]}]}
            try:
                async with httpx.AsyncClient(timeout=2) as client:
                    await client.post(os.environ['OTLP_URL'],json=payload)
            except httpx.HTTPError:
                pass  # The persistent DB trace is always the authoritative export.
