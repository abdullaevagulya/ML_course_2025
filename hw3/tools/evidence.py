"""Select evidence produced by the current runtime and configuration."""
import json
from app import db

def matching(record,config):
    return record.get('versions')==db.versions(db.config(config))

def selected_runs(config,split):
    matches=[]
    expected=24 if split=='eval' else 12
    for path in sorted((db.ROOT/'artifacts/eval').glob('*/manifest.json')):
        manifest=json.loads(path.read_text())
        if (manifest.get('purpose')!='final_comparison' or manifest['config']['name']!=config
                or manifest['split']!=split or not matching(manifest,config)):
            continue
        files=sorted(path.parent.glob(split+'-*.json'))
        rows=[json.loads(p.read_text()) for p in files]
        keys={(r['case_id'],r['attempt']) for r in rows}
        complete=all((f'{split}-{i:02}',a) in keys for i in range(1,expected+1) for a in [1,2])
        if complete:
            matches.append((path.parent,manifest,files,rows))
    return matches[-1:]

def selected_loads(config):
    matches={}
    for path in sorted((db.ROOT/'artifacts/load').glob('*/summary.json')):
        row=json.loads(path.read_text())
        if row.get('config')==config and matching(row,config):
            matches[row['concurrency']]=(path,row)
    return [matches[k] for k in sorted(matches)]
