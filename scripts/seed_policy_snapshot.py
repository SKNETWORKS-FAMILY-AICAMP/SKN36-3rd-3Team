"""Explicit seed from reviewed raw merged list/detail exports; never from RAG text."""
import argparse
from pathlib import Path
from check_policy_updates import canonical,read,write,CheckError
import json

def load(paths,source):
    rows={}
    for path in paths:
        data=read(path) if path.suffix=='.json' else [json.loads(x) for x in path.read_text(encoding='utf-8-sig').splitlines() if x.strip()]
        if not isinstance(data,list): raise CheckError('Expected array or JSONL')
        for raw in data:
            if not any(k.startswith('detail_') and v for k,v in raw.items()): raise CheckError('Merged detail required; list-only baseline forbidden')
            row=canonical(raw,source);sid=row['servId']
            if sid in rows: raise CheckError('Duplicate seed ID')
            rows[sid]=row
    if not rows: raise CheckError('Empty seed')
    return rows
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--store',type=Path,required=True);p.add_argument('--central',type=Path,nargs='+',required=True);p.add_argument('--local',type=Path,nargs='+',required=True);p.add_argument('--confirm-reviewed',action='store_true',required=True);a=p.parse_args()
    if (a.store/'state.json').exists(): raise CheckError('Refusing overwrite')
    state={'schema_version':2,'sources':{'central_welfare':load(a.central,'central_welfare'),'local_welfare':load(a.local,'local_welfare')}}
    write(a.store/'state.json',state);write(a.store/'pending.json',None);(a.store/'runs').mkdir(exist_ok=True);(a.store/'runs'/'.gitkeep').touch()
