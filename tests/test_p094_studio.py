import json,sys,threading,unittest,urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
HERE=Path(__file__).resolve();PLUGIN=HERE.parents[1]/'plugins'/'astra-lean';sys.path.insert(0,str(PLUGIN/'studio'));import server
class P094Studio(unittest.TestCase):
 def test_local_qualification_dashboard_and_data_are_read_only(self):
  token='p094-local-test';http=ThreadingHTTPServer(('127.0.0.1',0),server.make_handler(token));worker=threading.Thread(target=http.serve_forever,daemon=True);worker.start()
  try:
   base=f'http://127.0.0.1:{http.server_port}/{token}'
   with urllib.request.urlopen(base+'/qualification') as r:
    page=r.read().decode('utf-8');self.assertEqual(r.status,200);self.assertIn('Gate bloqueado para execução',page);self.assertIn('Tokens e entrada nova',page);self.assertIn('Qualidade',page);self.assertIn('Latência',page);self.assertIn('Revisão humana',page)
   with urllib.request.urlopen(base+'/qualification-data') as r:
    data=json.loads(r.read());self.assertEqual(r.status,200);self.assertEqual(len(data['matrix']['workloads']),14);self.assertFalse(data['inference_started']);self.assertEqual(data['preflight']['eligible_orders'],{'AB':3,'BA':3});self.assertEqual(data['historical']['notice'].split(';')[0],'P09.1 only');self.assertEqual(data['source_kind'],'P09.4 preparation demo; no inference results')
  finally:http.shutdown();http.server_close();worker.join(timeout=2)
 def test_p095_developer_matrix_endpoint_is_read_only_and_separate(self):
  token='p095-local-test';http=ThreadingHTTPServer(('127.0.0.1',0),server.make_handler(token));worker=threading.Thread(target=http.serve_forever,daemon=True);worker.start()
  try:
   base=f'http://127.0.0.1:{http.server_port}/{token}'
   with urllib.request.urlopen(base+'/developer-intelligence') as r:
    page=r.read().decode('utf-8');self.assertEqual(r.status,200);self.assertIn('Developer Intelligence',page);self.assertIn('ARENA-01',page);self.assertIn('Nenhuma alegação',page)
   with urllib.request.urlopen(base+'/developer-intelligence-data') as r:
    data=json.loads(r.read());self.assertEqual(r.status,200);self.assertEqual(data['requalification']['selective_candidate_count'],13);self.assertFalse(data['inference_started']);self.assertEqual(data['human_independent_review'],'pending');self.assertFalse(data['token_savings_claimed'])
  finally:http.shutdown();http.server_close();worker.join(timeout=2)
if __name__=='__main__':unittest.main()
