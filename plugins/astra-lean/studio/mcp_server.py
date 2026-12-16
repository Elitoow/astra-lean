"""Experimental stdio MCP adapter. Standard library, read-only metrics, explicit profile tool."""
import sys,json
from pathlib import Path
import monitor, efficiency
URI='ui://astra-lean/studio-v070.html'
BAND_URI='ui://astra-lean/band-v070.html'
HERE=Path(__file__).resolve().parent
registry=monitor.SessionRegistry()
current_thread=monitor.CurrentThread()
TOOL_DEFS=[
 ('astra_studio','Open the experimental Studio UI on a compatible MCP Apps host. No session scan.',{},[],True),
 ('astra_band','Open the compact Band in a conversation. No session scan.',{},[],True),
 ('astra_profile','Read local advisory profile.',{},[],True),
 ('astra_set_profile','Save local advisory profile only when user explicitly requests a profile change.',{'mode':{'type':'string','enum':list(monitor.MODES)}},['mode'],False),
 ('astra_sessions','List recent local session filenames only after user authorizes local session discovery.',{},[],True),
 ('astra_current','Read the exact local session associated with this UI call by host metadata. No arbitrary thread arguments.',{},[],True),
 ('astra_efficiency','Analyze local response usage; default updates local structured index. Explicit stateless mode includes repeated-command signal.',{'days':{'type':'integer','enum':[1,7,30]},'indexed':{'type':'boolean'}},['days'],False),
 ('astra_snapshot','Read structured cumulative usage from a previously listed local session only with user authorization.',{'id':{'type':'string','pattern':'^[a-f0-9]{64}$'}},['id'],True),
]
def tools():
    out=[]
    for name,desc,props,req,readonly in TOOL_DEFS:
        d={'name':name,'description':desc,'inputSchema':{'type':'object','properties':props,'required':req,'additionalProperties':False},'annotations':{'readOnlyHint':readonly,'destructiveHint':False,'idempotentHint':True,'openWorldHint':False}}
        if name in ('astra_studio','astra_band'):
            is_band=name=='astra_band'
            d['title']='Astra Lean Band' if is_band else 'Astra Lean Studio'
            d['_meta']={'ui':{'resourceUri':BAND_URI if is_band else URI,'visibility':['app']},'openai/ui':{'entrypoints':[{'type':'thread' if is_band else 'global'}]}}
        else: d['_meta']={'ui':{'visibility':['app']}}
        out.append(d)
    return out

def call(name,a,meta=None):
    if not isinstance(a,dict): raise ValueError('Invalid arguments')
    if name in ('astra_studio','astra_band'): return {'mode':monitor.profile(),'note':'Experimental UI; use local Studio if host does not render it.'}
    if name=='astra_profile': return {'mode':monitor.profile()}
    if name=='astra_set_profile': return {'mode':monitor.set_profile(a.get('mode'))}
    if name=='astra_sessions': return registry.discover()
    if name=='astra_current':
        if a: raise ValueError('No arguments accepted')
        return current_thread.snapshot(meta)
    if name=='astra_efficiency':
        if set(a)-{'days','indexed'} or 'days' not in a or type(a.get('indexed',True)) is not bool: raise ValueError('Expected days and optional indexed boolean')
        return efficiency.report(a['days']) if a.get('indexed',True) else efficiency.report(a['days'],indexed=False)
    if name=='astra_snapshot': return registry.snapshot(a.get('id'))
    raise ValueError('Unknown tool')

def dispatch(m,p):
    if m=='initialize': return {'protocolVersion':p.get('protocolVersion','2025-11-25') if p.get('protocolVersion') in ('2024-11-05','2025-03-26','2025-06-18','2025-11-25') else '2025-11-25','capabilities':{'tools':{},'resources':{}},'serverInfo':{'name':'astra-lean-studio','version':'0.9.0-alpha.1'}}
    if m=='ping': return {}
    if m=='tools/list': return {'tools':tools()}
    if m=='resources/list': return {'resources':[{'uri':u,'name':n,'mimeType':'text/html;profile=mcp-app'} for u,n in [(URI,'Astra Lean Studio'),(BAND_URI,'Astra Lean Band')]]}
    if m=='resources/templates/list': return {'resourceTemplates':[]}
    if m=='resources/read' and p.get('uri') in (URI,BAND_URI):
        u=p['uri']; filename='band.html' if u==BAND_URI else 'index.html'
        return {'contents':[{'uri':u,'mimeType':'text/html;profile=mcp-app','text':(HERE/filename).read_text(encoding='utf-8')}]}
    if m=='tools/call':
        try:
            data=call(p.get('name'),p.get('arguments',{}),p.get('_meta')); return {'content':[{'type':'text','text':json.dumps(data,ensure_ascii=False)}],'structuredContent':{'data':data}}
        except (OSError,ValueError,TypeError): return {'content':[{'type':'text','text':'Invalid request or data unavailable'}],'isError':True}
    raise KeyError(m)

def main():
    for line in sys.stdin:
        try:
            msg=json.loads(line)
            if not isinstance(msg,dict) or 'id' not in msg: continue
            response={'jsonrpc':'2.0','id':msg['id']}
            try: response['result']=dispatch(msg.get('method'),msg.get('params') or {})
            except KeyError: response['error']={'code':-32601,'message':'Method not found'}
            except (ValueError,TypeError,AttributeError,OSError): response['error']={'code':-32602,'message':'Invalid request'}
            print(json.dumps(response,ensure_ascii=True),flush=True)
        except (ValueError,TypeError): continue
if __name__=='__main__': main()
