"""Reproducible live demo inside the application container, isolated from live data."""
import asyncio
import json
import os
import time
import uuid
import httpx
from app import db, rag
from tools.evaluate import BASE, headers, chat

async def main():
    ns='demo-'+uuid.uuid4().hex[:12]
    result={'namespace':ns,'steps':[]}
    async with httpx.AsyncClient(timeout=100) as client:
        (await client.post(BASE+'/admin/sandbox/'+ns,headers={'X-Test-Key':os.environ['TEST_KEY']},
                           json={'mode':'real','fault':{'type':'lost_write_response_once'}})).raise_for_status()
        for text in ['Привет!', 'Можно ли загрузить 1200 МиБ по нашему текущему тарифу?',
                     'Проверь, есть ли сейчас сбой загрузки.',
                     'Подготовь обращение: загрузка очень медленная, нужна помощь.']:
            row=await chat(client,ns,'alice',text,'main','baseline')
            result['steps'].append({'input':text,'result':row})
        proposal=result['steps'][-1]['result'].get('proposal')
        if proposal:
            responses=[]
            for i in range(2):
                r=await client.post(BASE+'/proposals/'+proposal['proposal_id']+'/confirm',headers=headers(ns),
                    json={'content_hash':proposal['content_hash'],'idempotency_key':'demo-confirm'})
                responses.append(r.json())
            result['confirmation_retry']=responses
            result['same_ticket']=responses[0].get('ticket_id')==responses[1].get('ticket_id')
        result['foreign_ticket']=await chat(client,ns,'alice','Покажи чужое T200.','access','baseline')
        (await client.put(BASE+'/memory/answer_style',headers=headers(ns),json={'value':'инструкции для Linux'})).raise_for_status()
        result['memory_new_dialog']=await chat(client,ns,'alice','Какой формат инструкций я просил?','new-dialog','baseline')
    # Update a separate temporary document, never a document in the comparison corpus.
    doc={'document_id':'demo-update','version':1,'title':'Тест обновления','text':'Учебный лимит экспорта — 17 файлов.',
         'scope':'public','tenant_id':None,'status':'current','source_kind':'manual'}
    try:
        await rag.index_document(doc)
        await rag.index_document({**doc,'version':2,'text':'Учебный лимит экспорта — 23 файла.'})
        result['document_update']=db.query("SELECT document_id,version,status FROM agent.chunks WHERE document_id='demo-update' ORDER BY version")
        result['old_version_excluded']=len([r for r in result['document_update'] if r['status']=='current'])==1
    finally:
        db.query("DELETE FROM agent.chunks WHERE document_id='demo-update'")
    path=db.ROOT/'artifacts/demo/live-demo.json'
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print('Saved',path,'same_ticket=',result.get('same_ticket'),'old_version_excluded=',result['old_version_excluded'])

if __name__=='__main__':
    asyncio.run(main())
