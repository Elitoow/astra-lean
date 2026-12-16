#!/usr/bin/env python3
"""Synthetic local I/O and output-size comparison. No model, no token estimate."""
import contextlib,datetime as dt,io,json,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'plugins/astra-lean/studio'),str(ROOT/'plugins/astra-lean/skills/astra-lean/scripts')]
import efficiency,log_preview

def run():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); now=dt.datetime.now(dt.timezone.utc); p=root/'sessions'/now.date().strftime('%Y/%m/%d');p.mkdir(parents=True)
        thread='019f0aaf-4ff1-7283-993f-c36fd4380f6e'; file=p/f'rollout-fixture-{thread}.jsonl'
        with file.open('w',encoding='utf-8') as f:
            f.write(json.dumps({'type':'session_meta','payload':{'id':thread,'cwd':'SyntheticProject'}})+'\n')
            for i in range(2000):
                f.write(json.dumps({'type':'response_item','payload':{'type':'message','content':'x'*1000}})+'\n')
                f.write(json.dumps({'type':'token_usage_record','timestamp':now.isoformat(),'payload':{'response_id':f'resp_{i}','thread_id':thread,'model':'fixture','usage':{'input_tokens':100,'cached_input_tokens':80,'output_tokens':20,'reasoning_output_tokens':5,'total_tokens':120}}})+'\n')
        base=efficiency.report(7,root,now); db=root/'state/ledger.sqlite3'; cold=efficiency.report(7,root,now,index_path=db); warm=efficiency.report(7,root,now,index_path=db)
        assert base['total']==cold['total']==warm['total'] and warm['total']['responses']==2000
        assert warm['coverage']['bytes_read']==0 and cold['coverage']['index_complete_files']==1
        log=root/'synthetic.log';log.write_text(''.join(f'progress line {i}: '+('x'*90)+'\n' for i in range(10000))+'ERROR fixture failure\n',encoding='utf-8')
        buf=io.StringIO()
        with contextlib.redirect_stdout(buf): log_preview.preview(log)
        assert 'ERROR fixture failure' in buf.getvalue() and 'omitted' in buf.getvalue()
        return {'scope':'Synthetic fixture only; raw bytes read/preview bytes, NOT model tokens, API or subscription savings.', 'responses':2000,'identical_totals':True,'stateless_raw_bytes':base['coverage']['bytes_read'],'cold_index_raw_bytes':cold['coverage']['bytes_read'],'warm_index_raw_bytes':warm['coverage']['bytes_read'],'index_database_bytes':db.stat().st_size,'raw_log_bytes':log.stat().st_size,'preview_utf8_bytes':len(buf.getvalue().encode()),'diagnostic_preserved':True}
if __name__=='__main__': print(json.dumps(run(),indent=2))
