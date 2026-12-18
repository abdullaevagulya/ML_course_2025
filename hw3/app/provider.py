import asyncio
import hashlib
import json
import math
import os
import re
import time
import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
from app import db
from app.telemetry import active_trace

class BudgetExceeded(Exception):
    pass

class ProviderError(Exception):
    pass

def retry_after(value, fallback):
    if value is None:
        return fallback
    try:
        delay=float(value)
    except (ValueError,TypeError):
        try:
            delay=(parsedate_to_datetime(value)-datetime.now(timezone.utc)).total_seconds()
        except (ValueError,TypeError,OverflowError):
            return fallback
    return max(0,delay) if math.isfinite(delay) else fallback

def mock_embedding(text):
    vector = [0.0]*256
    for word in re.findall(r'\w+',text.lower()):
        index = int(hashlib.sha256(word.encode()).hexdigest()[:8],16)%256
        vector[index] += 1
    norm = math.sqrt(sum(x*x for x in vector)) or 1
    return [x/norm for x in vector]

async def embedding(text, kind='query', mode=None, namespace=None):
    began=time.monotonic()
    trace=active_trace.get()
    mode = mode or os.getenv('LLM_MODE','real')
    model = f'emb://{os.environ.get("YANDEX_FOLDER_ID","")}/text-search-{kind}/latest'
    cachekey = db.digest([mode,model,text])
    rows = db.query('SELECT embedding FROM agent.embedding_cache WHERE key=%s',(cachekey,))
    if rows:
        if trace:
            trace.metrics['embedding_cache_hits']+=1
            with trace.span('embedding',model=model,cache_hit=True,tokens=0,cost_rub=0):
                pass
        return rows[0]['embedding']
    usage=None
    error=None
    if mode == 'mock':
        value = mock_embedding(text)
    else:
        async with httpx.AsyncClient(timeout=25) as client:
            for attempt in range(3):
                response = await client.post('https://ai.api.cloud.yandex.net/v1/embeddings',
                    headers={'Authorization':'Bearer '+os.environ['YANDEX_API_KEY'],
                             'OpenAI-Project':os.environ['YANDEX_FOLDER_ID']},
                    json={'model':model,'input':text})
                if response.status_code in {429,500,502,503,504} and attempt<2:
                    await asyncio.sleep(retry_after(response.headers.get('Retry-After'),2**attempt))
                    continue
                response.raise_for_status()
                result=response.json()
                value = result['data'][0]['embedding']
                usage=result.get('usage')
                break
    tokens=(usage or {}).get('total_tokens',(usage or {}).get('prompt_tokens'))
    cost=tokens*0.0101/1000 if tokens is not None else (0 if mode=='mock' else None)
    record={'model':model,'mode':mode,'text_hash':db.digest(text),'tokens':tokens,
            'cost_rub':cost,'usage_source':'provider' if usage else mode,
            'usage_unavailable_reason':None if tokens is not None or mode=='mock' else 'provider did not return token usage',
            'duration_s':time.monotonic()-began,'trace_id':trace.id if trace else None}
    db.put('embedding_usage',uuid.uuid4().hex,record,trace.identity['ns'] if trace else (namespace or 'maintenance'))
    if trace:
        trace.metrics['embedding_tokens']+=tokens or 0
        trace.metrics['embedding_cost_rub']+=cost or 0
        if cost is None:
            trace.metrics['cost_complete']=False
        with trace.span('embedding',**record):
            pass
    db.query('INSERT INTO agent.embedding_cache(key,model,embedding) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',
             (cachekey,model,db.Jsonb(value)))
    return value

class Provider:
    def __init__(self,config,trace,fault=None,mode=None):
        self.config=config
        self.trace=trace
        self.fault=fault or {}
        self.mode=mode or os.getenv('LLM_MODE','real')
        self.script=list(self.fault.get('script',[]))
        self.failures=0

    async def generate(self,inputs,tools,instructions,tool_choice='auto'):
        config=self.config
        total_chars=len(json.dumps([inputs,tools,instructions],ensure_ascii=False))
        if total_chars>config['max_input_chars']:
            raise BudgetExceeded('input context limit')
        # Conservative byte-token upper bound before provider invocation; actual usage afterwards.
        reservation=(len(json.dumps([inputs,tools,instructions],ensure_ascii=False).encode())/1000*config['price_input_rub_per_1000']
                     +config['max_output_tokens']/1000*config['price_output_rub_per_1000'])
        if self.trace.metrics['cost_rub']+reservation>float(os.getenv('MAX_REQUEST_RUB','60')):
            raise BudgetExceeded('pre-call cost reservation limit')
        payload={'model':f'gpt://{os.environ.get("YANDEX_FOLDER_ID","")}/{config["model"]}',
                 'instructions':instructions,'input':inputs,'tools':tools,
                 'stream':True,'temperature':config['temperature'],'max_output_tokens':config['max_output_tokens'],
                 'tool_choice':tool_choice}
        for attempt in range(config['retries']+1):
            if self.trace.metrics['llm_calls']>=config['max_steps']:
                raise BudgetExceeded('LLM call limit (including retries)')
            self.trace.metrics['llm_calls']+=1
            began=time.monotonic()
            emitted=False
            retry_delay=0.25*(2**attempt)
            try:
                with self.trace.span('llm',model=payload['model'],prompt_version=config['prompt_version'],
                                     temperature=config['temperature'],attempt=attempt,input_chars=total_chars,
                                     max_output_tokens=config['max_output_tokens']) as attrs:
                    attrs.update(usage=None,cost_rub=None,usage_unavailable_reason='no terminal usage received',
                                 first_fragment_s=None,text_ttft_s=None)
                    if self.mode=='mock':
                        if self.fault.get('type') in {'429','5xx','timeout'} and self.failures < self.fault.get('count',1):
                            self.failures+=1
                            raise ProviderError(self.fault['type'])
                        if self.fault.get('type')=='slow':
                            await asyncio.sleep(10)
                        item=self.script.pop(0) if self.script else {'type':'text','text':'Здравствуйте! Чем помочь?'}
                        if item['type']=='call':
                            output=[{'type':'function_call','call_id':'mock-'+str(self.trace.metrics['llm_calls']),
                                     'name':item['name'],'arguments':json.dumps(item.get('args',{}))}]
                        else:
                            output=[]
                            for part in re.findall(r'.{1,12}',item['text']):
                                emitted=True
                                yield {'type':'text','text':part}
                                await asyncio.sleep(0)
                        attrs.update(usage_source='mock',ttft_s=time.monotonic()-began,
                                     first_fragment_s=time.monotonic()-began,cost_rub=0,
                                     usage_unavailable_reason='mock, no billing')
                        yield {'type':'result','output':output,'usage':{}}
                        return
                    async with httpx.AsyncClient(timeout=config['provider_timeout']) as client:
                        async with client.stream('POST','https://ai.api.cloud.yandex.net/v1/responses',
                            headers={'Authorization':'Bearer '+os.environ['YANDEX_API_KEY'],
                                     'OpenAI-Project':os.environ['YANDEX_FOLDER_ID']},json=payload) as response:
                            if response.status_code != 200:
                                await response.aread()
                                attrs['http_status']=response.status_code
                                if response.status_code in {429,500,502,503,504}:
                                    retry_delay=retry_after(response.headers.get('Retry-After'),retry_delay)
                                    raise ProviderError(f'provider HTTP {response.status_code}')
                                raise ValueError(f'provider HTTP {response.status_code}: {response.text[:400]}')
                            attrs['http_status']=200
                            async for line in response.aiter_lines():
                                if not line.startswith('data:'):
                                    continue
                                data=line[5:].strip()
                                if data=='[DONE]':
                                    continue
                                event=json.loads(data)
                                typ=event.get('type')
                                if typ in {'response.output_text.delta','response.function_call_arguments.delta'} and event.get('delta'):
                                    if attrs['first_fragment_s'] is None:
                                        attrs['first_fragment_s']=time.monotonic()-began
                                if typ=='response.output_item.added' and event.get('item',{}).get('type')=='function_call' and attrs['first_fragment_s'] is None:
                                    attrs['first_fragment_s']=time.monotonic()-began
                                if typ=='response.output_text.delta' and event.get('delta'):
                                    if not emitted:
                                        attrs['ttft_s']=time.monotonic()-began
                                        attrs['text_ttft_s']=attrs['ttft_s']
                                    emitted=True
                                    yield {'type':'text','text':event['delta']}
                                elif typ in {'response.completed','response.failed','response.incomplete'}:
                                    result=event['response']
                                    usage=result.get('usage')
                                    if not usage:
                                        self.trace.metrics['cost_complete']=False
                                        self.trace.metrics['unknown_usage_calls']+=1
                                    usage=usage or {}
                                    it=usage.get('input_tokens',0)
                                    ot=usage.get('output_tokens',0)
                                    cost=(it*config['price_input_rub_per_1000']+ot*config['price_output_rub_per_1000'])/1000
                                    self.trace.metrics['input_tokens']+=it
                                    self.trace.metrics['output_tokens']+=ot
                                    self.trace.metrics['cost_rub']+=cost
                                    attrs.update(usage=usage,cost_rub=cost if usage else None,usage_source='provider',
                                                 usage_unavailable_reason=None if usage else 'terminal response has no usage',
                                                 provider_status=result.get('status'))
                                    if result.get('error') or typ=='response.failed':
                                        raise ProviderError(str(result.get('error')))
                                    if typ=='response.incomplete':
                                        raise BudgetExceeded('provider output limit')
                                    yield {'type':'result','output':result.get('output',[]),'usage':usage}
                                    return
                                elif typ=='error':
                                    raise ProviderError(str(event.get('message',event)))
                            raise ProviderError('provider stream ended without terminal event')
            except (httpx.TimeoutException,httpx.TransportError,ProviderError) as exc:
                if self.mode!='mock' and attrs.get('usage') is None and attrs.get('http_status') in {None,200}:
                    self.trace.metrics['unknown_usage_calls']+=1
                    self.trace.metrics['cost_complete']=False
                # Never concatenate a retried generation after already emitting partial text.
                if emitted or attempt>=config['retries']:
                    raise ProviderError(str(exc)) from exc
                self.trace.metrics['retries']+=1
                await asyncio.sleep(retry_delay)
