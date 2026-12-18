import json
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest
from app import db
from app import provider as module
from app.security import IDENTITIES
from app.telemetry import Trace, active_trace

def trace():
    return Trace({**IDENTITIES['alice'],'ns':'test-provider-'+uuid.uuid4().hex[:8]},db.config(),uuid.uuid4().hex)

def sse(*events):
    return ''.join('data: '+json.dumps(event)+'\n\n' for event in events)

def client(monkeypatch,handler):
    original=httpx.AsyncClient
    monkeypatch.setattr(module.httpx,'AsyncClient',lambda **kw:original(transport=httpx.MockTransport(handler),**kw))

def test_retry_after_seconds_dates_and_invalid():
    assert module.retry_after('12',.5)==12
    assert module.retry_after('-1',.5)==0
    assert module.retry_after('nan',.5)==.5
    assert module.retry_after('not a date',.5)==.5
    date=format_datetime(datetime.now(timezone.utc)+timedelta(seconds=30))
    assert 28<module.retry_after(date,.5)<=30

@pytest.mark.asyncio
async def test_retry_after_is_not_shortened_and_tool_ttft(monkeypatch):
    calls=[]
    sleeps=[]
    def handler(request):
        calls.append(request)
        if len(calls)==1:
            return httpx.Response(429,headers={'Retry-After':'12'})
        return httpx.Response(200,text=sse(
            {'type':'response.function_call_arguments.delta','delta':'{"service_id":'},
            {'type':'response.completed','response':{'status':'completed','output':[
                {'type':'function_call','name':'get_service_status','call_id':'one','arguments':'{"service_id":"upload"}'}],
                'usage':{'input_tokens':10,'output_tokens':5}}}))
    async def sleep(value):
        sleeps.append(value)
    client(monkeypatch,handler)
    monkeypatch.setattr(module.asyncio,'sleep',sleep)
    t=trace()
    items=[x async for x in module.Provider(db.config(),t,mode='real').generate([{'role':'user','content':'test'}],[],'test')]
    assert len(calls)==2 and sleeps==[12]
    successful=[s for s in t.spans if s['name']=='llm' and s['status']=='ok'][0]
    assert successful['attributes']['first_fragment_s'] is not None
    assert successful['attributes']['text_ttft_s'] is None
    assert t.metrics['input_tokens']==10 and t.metrics['output_tokens']==5
    assert t.metrics['unknown_usage_calls']==0

@pytest.mark.asyncio
async def test_partial_stream_not_retried_and_usage_unknown(monkeypatch):
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200,text=sse({'type':'response.output_text.delta','delta':'Частичный текст'}))
    client(monkeypatch,handler)
    t=trace()
    with pytest.raises(module.ProviderError):
        _=[x async for x in module.Provider(db.config(),t,mode='real').generate([{'role':'user','content':'test'}],[],'test')]
    assert len(calls)==1
    assert t.metrics['unknown_usage_calls']==1 and not t.metrics['cost_complete']
    assert t.spans[0]['attributes']['cost_rub'] is None

@pytest.mark.asyncio
async def test_embedding_usage_and_cache(monkeypatch):
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200,json={'data':[{'embedding':[1.,0.,0.]}],
                                      'usage':{'prompt_tokens':7,'total_tokens':7}})
    client(monkeypatch,handler)
    t=trace()
    token=active_trace.set(t)
    try:
        text=uuid.uuid4().hex
        one=await module.embedding(text,mode='real')
        two=await module.embedding(text,mode='real')
        assert one==two and len(calls)==1
        assert t.metrics['embedding_tokens']==7
        assert t.metrics['embedding_cache_hits']==1
        assert t.metrics['embedding_cost_rub']==pytest.approx(.0000707)
        rows=db.objects('embedding_usage',t.identity['ns'])
        assert len(rows)==1 and rows[0]['tokens']==7
    finally:
        active_trace.reset(token)
