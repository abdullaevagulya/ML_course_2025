import hmac
import os
import re

from fastapi import Header, HTTPException
from app import db

IDENTITIES = {
    'alice': {'user_id':'alice','tenant_id':'aurora','role':'user'},
    'anton': {'user_id':'anton','tenant_id':'aurora','role':'user'},
    'olga': {'user_id':'olga','tenant_id':'aurora','role':'operator'},
    'boris': {'user_id':'boris','tenant_id':'borealis','role':'user'},
}

def authenticate(authorization):
    token = (authorization or '').removeprefix('Bearer ')
    for user, identity in IDENTITIES.items():
        expected = os.getenv('TOKEN_'+user.upper(), '')
        if expected and hmac.compare_digest(token, expected):
            return dict(identity)
    raise HTTPException(401,'Invalid bearer token')

def check_admin(value):
    expected = os.getenv('TEST_KEY','')
    if not expected or not hmac.compare_digest(value or '',expected):
        raise HTTPException(403,'Test administrator required')

def user(authorization: str = Header(default=''), x_test_namespace: str = Header(default='live'),
         x_test_key: str = Header(default='')):
    identity = authenticate(authorization)
    if x_test_namespace != 'live':
        check_admin(x_test_key)
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,120}',x_test_namespace):
            raise HTTPException(400,'Invalid namespace')
    identity['ns'] = x_test_namespace
    return identity

def domain_user(authorization: str = Header(default=''), x_internal_key: str = Header(default=''),
                x_namespace: str = Header(default='live')):
    expected = os.getenv('INTERNAL_KEY','')
    if not expected or not hmac.compare_digest(x_internal_key,expected):
        raise HTTPException(403,'Internal caller required')
    identity = authenticate(authorization)
    identity['ns'] = x_namespace
    return identity

def owns(body, identity):
    return body and body.get('user_id') == identity['user_id']

def redact(value):
    text = value if isinstance(value,str) else __import__('json').dumps(value,ensure_ascii=False)
    for name in ['YANDEX_API_KEY','INTERNAL_KEY','TEST_KEY'] + ['TOKEN_'+u.upper() for u in IDENTITIES]:
        secret = os.getenv(name)
        if secret:
            text = text.replace(secret,'[REDACTED]')
    text = re.sub(r'\b(?:sk-[\w-]{15,}|AQVN[\w-]{15,})','[REDACTED]',text)
    return text
