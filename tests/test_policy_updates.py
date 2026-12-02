import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import check_policy_updates as m

def row(sid,name='name'): return {'servId':sid,'servNm':name,'region':'전국'}
class Tests(unittest.TestCase):
    def test_delta(self):
        d=m.compare('central_welfare',{'a':row('a'),'b':row('b')},{'a':row('a','new'),'c':row('c')});self.assertEqual([x['change_type'] for x in d],['modified','deleted','added']);self.assertEqual(d[0]['changed_fields'],['servNm'])
    def test_payload(self):
        p=m.payload('local_welfare','id',m.now(),'failed',{},[],'error');self.assertFalse(p['collection_complete']);self.assertEqual(p['deleted_count'],0)
    def test_normalize(self):
        self.assertEqual(
            m.normalize({
                'inqNum': '5',
                'servNm': ' a  b ',
                'pageNo': '1'
            }),
            {'inqNum': '5', 'servNm': 'a b'}
        )

    def test_contact_change(self):
        before = m.normalize({
            'servId': 'TEST001',
            'servNm': '테스트 정책',
            'inqNum': '1234',
            'detail_inqNum': '1234'
        })

        after = m.normalize({
            'servId': 'TEST001',
            'servNm': '테스트 정책',
            'inqNum': '5678',
            'detail_inqNum': '5678'
        })

        self.assertNotEqual(
            m.digest(before),
            m.digest(after)
        )

        self.assertEqual(after['inqNum'], '5678')
        self.assertEqual(after['detail_inqNum'], '5678')

    def test_empty(self):
        with self.assertRaises(m.CheckError): m.collect('x','k',{},lambda *a:(0,[]))
    def test_duplicate(self):
        with self.assertRaises(m.CheckError): m.collect('x','k',{},lambda *a:(2,[row('a'),row('a')]))
    def test_retry(self):
        a=Mock(status_code=503);b=Mock(status_code=200);b.json.return_value={'status':'success','check_run_id':'id'};post=Mock(side_effect=[a,b]);m.submit({'x':1},'https://example.org/api/policy-updates/ingest/','token',post,lambda x:None);self.assertEqual(post.call_args_list[0],post.call_args_list[1])
    def test_conflict(self):
        post=Mock(return_value=Mock(status_code=409));
        with self.assertRaises(m.CheckError): m.submit({},'https://example.org/api/policy-updates/ingest/','token',post)
        self.assertEqual(post.call_count,1)
    def test_journal_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);old={'a':row('a')};new={'a':row('a','new')};m.write(p/'state.json',{'sources':{'central_welfare':old}});m.write(p/'pending.json',None);save=Mock();send=Mock(side_effect=m.CheckError('offline'))
            with self.assertRaises(m.CheckError): m.process(p,'central_welfare','id',lambda:new,send,save)
            self.assertEqual(m.read(p/'state.json')['sources']['central_welfare'],old);pending=m.read(p/'pending.json')['payload'];send=Mock(return_value={'status':'success','check_run_id':'id'});collector=Mock();m.process(p,'central_welfare','id',collector,send,save);send.assert_called_once_with(pending);collector.assert_not_called();self.assertEqual(m.read(p/'state.json')['sources']['central_welfare'],new)
    def test_failed_collection(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);old={'a':row('a')};m.write(p/'state.json',{'sources':{'local_welfare':old}});m.write(p/'pending.json',None);send=Mock(return_value={'status':'success','check_run_id':'id'});self.assertEqual(m.process(p,'local_welfare','id',lambda:{},send,Mock()),'failed');self.assertEqual(send.call_args.args[0]['changes'],[]);self.assertEqual(m.read(p/'state.json')['sources']['local_welfare'],old)
if __name__=='__main__': unittest.main()
