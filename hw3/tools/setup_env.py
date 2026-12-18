"""Local setup. Never prints credentials. Existing .env is not overwritten."""
import os
import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1]
target = root / '.env'
if target.exists():
    print('.env already exists; preserved')
else:
    key_path = root.parent / 'api_ян.txt'
    key = os.getenv('YANDEX_API_KEY', '')
    if not key and key_path.exists():
        key = key_path.read_text().strip().strip('"\'')
    if not key:
        from getpass import getpass
        key = getpass('Yandex API key: ').strip()
    folder=os.getenv('YANDEX_FOLDER_ID') or input('Yandex Folder ID: ').strip()
    if not folder:
        raise SystemExit('Folder ID is required')
    values = {'YANDEX_API_KEY': key, 'YANDEX_FOLDER_ID': folder,
              'DB_PASSWORD': secrets.token_hex(16), 'INTERNAL_KEY': secrets.token_hex(24),
              'TEST_KEY': secrets.token_hex(24), 'LLM_MODE': 'real'}
    values.update({f'TOKEN_{u.upper()}': secrets.token_urlsafe(24) for u in ['alice','anton','olga','boris']})
    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w') as stream:
        stream.write(''.join(f'{k}={v}\n' for k,v in values.items()))
    print('Created private .env (0600); no credentials printed')
