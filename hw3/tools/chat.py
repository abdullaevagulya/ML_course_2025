"""Local CLI; credentials stay on this machine. No third-party packages required."""
import json
from pathlib import Path
import urllib.request
import uuid

root=Path(__file__).resolve().parents[1]
values=dict(line.split('=',1) for line in (root/'.env').read_text().splitlines() if '=' in line)
session=uuid.uuid4().hex
proposal=None

def request(path,body=None,method=None):
    req=urllib.request.Request('http://127.0.0.1:8083'+path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={'Authorization':'Bearer '+values['TOKEN_ALICE'],'Content-Type':'application/json'},method=method)
    return urllib.request.urlopen(req,timeout=100)

print('NimbusDesk · alice. /new, /remember key=value, /forget key, /confirm, /quit')
while True:
    try:
        text=input('\nВы: ').strip()
        if text=='/quit':
            break
        if text=='/new':
            session=uuid.uuid4().hex
            proposal=None
            print('Новый диалог')
            continue
        if text.startswith('/remember '):
            key,value=text[10:].split('=',1)
            with request('/memory/'+urllib.parse.quote(key),{'value':value},'PUT') as response:
                print(response.read().decode())
            continue
        if text.startswith('/forget '):
            with request('/memory/'+urllib.parse.quote(text[8:]),method='DELETE') as response:
                print(response.read().decode())
            continue
        if text=='/confirm':
            if not proposal:
                print('Нет предложения для подтверждения')
                continue
            with request('/proposals/'+proposal['proposal_id']+'/confirm',
                {'content_hash':proposal['content_hash'],'idempotency_key':proposal['proposal_id']}) as response:
                print(response.read().decode())
            continue
        if not text:
            continue
        proposal=None
        with request('/chat',{'text':text,'session_id':session,'idempotency_key':uuid.uuid4().hex}) as response:
            kind=''
            for line in response:
                line=line.decode().strip()
                if line.startswith('event:'):
                    kind=line[6:].strip()
                elif line.startswith('data:'):
                    item=json.loads(line[5:])
                    if kind=='text':
                        print(item['text'],end='',flush=True)
                    elif kind=='proposal':
                        proposal=item
                    elif kind=='error':
                        print('\nОшибка:',item)
            print()
            if proposal:
                print('Для создания: /confirm. Любое новое сообщение отзывает это предложение.')
    except (EOFError,KeyboardInterrupt):
        break
    except Exception as exc:
        print('Ошибка:',exc)
