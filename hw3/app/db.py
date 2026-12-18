import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]

@contextmanager
def connection():
    with psycopg.connect(os.environ['DATABASE_URL'], row_factory=dict_row) as conn:
        yield conn

def query(sql, params=()):
    with connection() as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []

def init_db():
    with connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(738311)')
        conn.execute('CREATE EXTENSION IF NOT EXISTS vector')
        conn.execute('CREATE SCHEMA IF NOT EXISTS agent')
        conn.execute('CREATE SCHEMA IF NOT EXISTS domain')
        for schema in ['agent', 'domain']:
            conn.execute(f'''CREATE TABLE IF NOT EXISTS {schema}.objects (
                ns text NOT NULL, kind text NOT NULL, id text NOT NULL,
                body jsonb NOT NULL, updated timestamptz NOT NULL DEFAULT now(),
                PRIMARY KEY(ns,kind,id))''')
        conn.execute('''CREATE TABLE IF NOT EXISTS agent.chunks (
            document_id text NOT NULL, version int NOT NULL, chunk_id int NOT NULL,
            status text NOT NULL, scope text NOT NULL, tenant_id text,
            body jsonb NOT NULL, embedding vector NOT NULL,
            PRIMARY KEY(document_id,version,chunk_id))''')
        conn.execute('''CREATE TABLE IF NOT EXISTS agent.memory_vectors (
            ns text NOT NULL, owner text NOT NULL, id text NOT NULL, version int NOT NULL,
            embedding vector NOT NULL, PRIMARY KEY(ns,owner,id))''')
        conn.execute('''CREATE TABLE IF NOT EXISTS agent.embedding_cache (
            key text PRIMARY KEY, model text NOT NULL, embedding jsonb NOT NULL)''')

def get(kind, ident, ns='live', schema='agent', conn=None):
    sql = f'SELECT body FROM {schema}.objects WHERE ns=%s AND kind=%s AND id=%s'
    rows = conn.execute(sql, (ns,kind,ident)).fetchall() if conn else query(sql,(ns,kind,ident))
    return rows[0]['body'] if rows else None

def put(kind, ident, body, ns='live', schema='agent', conn=None):
    sql = f'''INSERT INTO {schema}.objects(ns,kind,id,body) VALUES(%s,%s,%s,%s)
              ON CONFLICT(ns,kind,id) DO UPDATE SET body=EXCLUDED.body,updated=now()'''
    params = (ns,kind,ident,Jsonb(body))
    if conn:
        conn.execute(sql,params)
    else:
        query(sql,params)
    return body

def objects(kind, ns='live', schema='agent'):
    return [r['body'] for r in query(f'SELECT body FROM {schema}.objects WHERE ns=%s AND kind=%s ORDER BY updated,id',(ns,kind))]

def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def versions(config):
    # Include source content, not only git HEAD (working tree is useful during development).
    source = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
              for directory in ['app','configs','prompts','data']
              for p in (ROOT/directory).rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.name!='active.txt'}
    return {'config':digest(config),'source':digest(source),
            'corpus':digest((ROOT/'data/knowledge.jsonl').read_text()),
            'prompt':digest((ROOT/'prompts'/f'{config["prompt_version"]}.txt').read_text())}

def config(name=None):
    name = name or (ROOT/'configs/active.txt').read_text().strip()
    if name not in {'baseline','candidate'}:
        raise ValueError('Unknown configuration')
    return json.loads((ROOT/'configs'/f'{name}.json').read_text())
