"""Monthly welfare list/detail monitor and Django ingestion client. No RAG writes."""
import argparse, hashlib, json, os, re, time, unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen
import xml.etree.ElementTree as ET

LOCAL='https://apis.data.go.kr/B554287/LocalGovernmentWelfareInformations/LcgvWelfarelist'
CENTRAL='https://apis.data.go.kr/B554287/NationalWelfareInformationsV001/NationalWelfarelistV001'
REGIONS=['서울특별시','부산광역시','대구광역시','인천광역시','광주광역시','대전광역시','울산광역시','세종특별자치시','경기도','강원특별자치도','충청북도','충청남도','전북특별자치도','전라남도','경상북도','경상남도','제주특별자치도']
IGNORE={'pageNo','numOfRows','totalCount','detail_fetched','requested_region','region'}
class CheckError(Exception): pass

def normalize(row):
    return {k:re.sub(r'\s+',' ',unicodedata.normalize('NFC',str(v or ''))).strip() for k,v in sorted(row.items()) if k not in IGNORE}

def digest(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def fetch_page(url,key,params):
    if url == CENTRAL:
        params = {**params,
            "srchKeyCode": "003",
            "searchWrd": "",
            "orderBy": "date"}
    try:
        with urlopen(url+'?'+urlencode({'serviceKey':key,**params}),timeout=40) as response:
            root=ET.fromstring(response.read())
    except Exception as e:
        raise CheckError('API transport/XML failure: '+type(e).__name__) from None
    code=root.findtext('.//resultCode')
    if code not in ('0','00','0000'): raise CheckError('API returned non-success code')
    total=root.findtext('.//totalCount')
    if total is None or not total.isdigit(): raise CheckError('Missing/invalid totalCount')
    rows=[{c.tag:c.text for c in n} for n in root.findall('.//servList') if n.find('servId') is not None]
    return int(total),rows

def collect(url,key,extra,fetch=fetch_page):
    rows={}; total=None; page=1
    while True:
        n,batch=fetch(url,key,{'callTp':'L','pageNo':page,'numOfRows':100,**extra})
        if total is None: total=n
        if n!=total or (not batch and total>0): raise CheckError('Incomplete or changing pagination')
        for row in batch:
            row=normalize(row); sid=row.get('servId')
            if not sid or sid in rows: raise CheckError('Missing/duplicate policy ID')
            rows[sid]=row
        if len(rows)>=total: break
        page+=1
        if page>1000: raise CheckError('Page limit exceeded')
        time.sleep(.25)
    if len(rows)!=total or total==0: raise CheckError('Count mismatch or empty source; baseline preserved')
    return rows


import subprocess
import requests

# Git branch is the durable journal; only the workflow owns this branch.
def git_save(root, message):
    files = [
        'state.json', 'pending.json', 'runs',
        *[p.name for p in Path(root).glob('*-progress.json')]
    ]

    subprocess.run(
        ['git', '-C', str(root), 'add', '--', *files],
        check=True
    )

    result = subprocess.run(
        ['git', '-C', str(root), 'diff', '--cached', '--quiet']
    )

    if result.returncode == 1:
        subprocess.run(
            ['git', '-C', str(root), 'commit', '-m', message],
            check=True
        )
    elif result.returncode != 0:
        raise CheckError('Git staging verification failed')

    subprocess.run(
        ['git', '-C', str(root), 'push', 'origin',
         'HEAD:refs/heads/api-check-results'],
        check=True
    )


def now(): return datetime.now(timezone.utc).isoformat()

def compare(source,old,new):
    changes=[]
    for sid in sorted(old.keys()|new.keys()):
        before,after=old.get(sid),new.get(sid)
        # First detail observation is not a policy modification.
        if source == 'central_welfare' and before and after:
            if not any(k.startswith('detail_') for k in before):
                after = {
                    k: v for k, v in after.items()
                    if not k.startswith('detail_')
                }
        if digest(before)==digest(after): continue
        kind='added' if before is None else 'deleted' if after is None else 'modified'
        fields=sorted(k for k in before.keys()|after.keys() if before.get(k)!=after.get(k)) if kind=='modified' else []
        changes.append(dict(policy_id=sid,policy_name=(after or before)['servNm'],change_type=kind,before_data=before,after_data=after,changed_fields=fields))
    return changes

def payload(source,run_id,start,status,rows,changes,error=''):
    if len(changes)>10000: raise CheckError('Change count exceeds contract')
    return dict(source=source,external_run_id=run_id,started_at=start,completed_at=now(),status=status,collection_complete=status=='success',total_count=len(rows),added_count=sum(c['change_type']=='added' for c in changes),modified_count=sum(c['change_type']=='modified' for c in changes),deleted_count=sum(c['change_type']=='deleted' for c in changes),error_message=error,changes=changes)

def submit(data,url,token,post=requests.post,sleep=time.sleep):
    if not token or not (url.startswith('https://') or (not os.getenv('GITHUB_ACTIONS') and url.startswith('http://localhost:8001/'))) or not url.endswith('/api/policy-updates/ingest/'):
        raise CheckError('Invalid ingestion URL/token configuration')
    for attempt in range(3):
        try:
            r=post(url,json=data,headers={'Authorization':'Bearer '+token},timeout=(10,120),allow_redirects=False)
        except requests.RequestException:
            r=None
        if r is not None and r.status_code in (200,201):
            try: result=r.json()
            except ValueError: raise CheckError('Invalid ingestion response') from None
            if result.get('status')!='success' or not result.get('check_run_id'): raise CheckError('Unexpected ingestion response')
            return result
        if r is not None and r.status_code not in (429,500,502,503,504): raise CheckError(f'Ingestion HTTP {r.status_code}')
        if attempt<2: sleep(2**attempt)
    raise CheckError('Ingestion temporarily unavailable; pending retained')

def write(path,obj):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8');tmp.replace(p)

def read(path): return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def finish(root,state,pending,send,save):
    data=pending['payload']; result=send(data)
    if data['collection_complete']: state['sources'][data['source']]=pending['candidate']
    write(root/'state.json',state)
    write(root/'runs'/ (data['external_run_id']+'.json'),{'payload':data,'response':result})
    write(root/'pending.json',None)
    save(root,'Finalize '+data['external_run_id'])

def process(root,source,run_id,collector,send,save=git_save):
    state=read(root/'state.json'); pending=read(root/'pending.json')
    if state.get('schema_version',2)!=2 or not isinstance(state.get('sources'),dict): raise CheckError('Invalid snapshot schema')
    if pending: finish(root,state,pending,send,save)
    if (root/'runs'/(run_id+'.json')).exists(): return read(root/'runs'/(run_id+'.json'))['payload']['status']
    start=now(); old=state['sources'].get(source)
    try:
        if old is None: raise CheckError('Approved baseline missing')
        new=collector()
        if not new or len(new)<len(old)*.8: raise CheckError('Empty or >20% count drop; review required')
        data=payload(source,run_id,start,'success',new,compare(source,old,new))
    except CheckError as e:
        new=None; data=payload(source,run_id,start,'failed',{},[],str(e))
    pending={'payload':data,'candidate':new};write(root/'pending.json',pending)
    save(root,'Journal '+run_id) # durable BEFORE network request
    finish(root,state,pending,send,save)
    return data['status']

def detail(url,key,sid):
    try:
        with urlopen(url+'?'+urlencode({'serviceKey':key,'callTp':'D','servId':sid}),timeout=40) as r: root=ET.fromstring(r.read())
    except Exception as e: raise CheckError('Detail transport/XML failure: '+type(e).__name__) from None
    if root.findtext('.//resultCode') not in ('0','00','0000') or root.findtext('.//servId')!=sid: raise CheckError('Detail response invalid')
    # Preserve repeated leaf values, ignore volatile fields.
    fields={}
    for n in root.iter():
        if len(n)==0 and n.tag not in IGNORE|{'resultCode','resultMessage','servId'} and (n.text or '').strip(): fields.setdefault(n.tag,[]).append(n.text)
    if not fields: raise CheckError('Empty detail')
    return {'detail_'+k: v[0] if len(v)==1 else json.dumps(v,ensure_ascii=False) for k,v in fields.items()}

def canonical(row,source):
    if source == 'central_welfare':
        row = {k: v for k, v in row.items()
               if k not in {'inqNum', 'detail_inqNum'}}
    r=normalize(row); r['region']='전국' if source=='central_welfare' else r.get('detail_ctpvNm') or r.get('ctpvNm') or str(row.get('region',''))
    if not r.get('servId') or len(r['servId'])>255 or not r.get('servNm') or len(r['servNm'])>500 or not r['region']: raise CheckError('Missing ID/name/region')
    return r

def live(source):
    key=os.getenv('DATA_GO_KR_API_KEY') or os.getenv('PUBLIC_DATA_API_KEY')
    central=source=='central_welfare'; key=(os.getenv('CENTRAL_WELFARE_API_KEY') or key) if central else key
    if not key: raise CheckError('Missing public API secret')
    url=CENTRAL if central else LOCAL
    durl=os.getenv('CENTRAL_DETAIL_URL','https://apis.data.go.kr/B554287/NationalWelfareInformationsV001/NationalWelfaredetailedV001') if central else LOCAL.replace('LcgvWelfarelist','LcgvWelfaredetailed')
    rows={}
    for region in ([None] if central else REGIONS):
        batch=collect(url,key,{} if central else {'ctpvNm':region})
        if rows.keys() & batch.keys(): raise CheckError('Cross-region duplicate ID')
        rows.update(batch)
    # Full detail sweep; quota must be explicitly confirmed before running.
    limit=int(os.getenv('POLICY_DETAIL_LIMIT') or '0')
    if len(rows)>limit: raise CheckError('Detail quota not confirmed or insufficient')
    for sid,row in rows.items():
        row.update(detail(durl,key,sid)); rows[sid]=canonical(row,source);time.sleep(.4)
    return rows

def main():
    p=argparse.ArgumentParser();p.add_argument('--store',type=Path,required=True);p.add_argument('--source',choices=['central_welfare','local_welfare'],required=True);p.add_argument('--run-id',required=True);a=p.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,150}',a.run_id): raise CheckError('Invalid run ID')
    send=lambda data:submit(data,os.getenv('POLICY_UPDATE_API_URL',''),os.getenv('POLICY_UPDATE_API_TOKEN',''))
    return 0 if process(a.store,a.source,a.run_id,lambda:live(a.source),send)=='success' else 2
if __name__=='__main__': raise SystemExit(main())
