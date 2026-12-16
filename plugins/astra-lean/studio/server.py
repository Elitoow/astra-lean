"""Local Studio companion. No API calls, no external network, no automatic scans."""
import argparse, json, secrets, webbrowser, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import monitor, efficiency

HERE=Path(__file__).resolve().parent

def make_handler(token):
    registry=monitor.SessionRegistry()
    lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def reply(self,status,data,ctype='application/json; charset=utf-8'):
            body=json.dumps(data,ensure_ascii=False).encode() if not isinstance(data,bytes) else data
            self.send_response(status); self.send_header('Content-Type',ctype); self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('X-Frame-Options','DENY')
            self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers(); self.wfile.write(body)
        def allowed(self):
            host=f'127.0.0.1:{self.server.server_port}'
            return self.headers.get('Host')==host and self.headers.get('Origin') in (None,'http://'+host) and self.path.startswith('/'+token+'/')
        def do_GET(self):
            if not self.allowed(): return self.reply(403,{'error':'Forbidden'})
            route=urlsplit(self.path).path[len(token)+2:]
            if not route: return self.reply(200,(HERE/'index.html').read_bytes(),'text/html; charset=utf-8')
            if route=='band': return self.reply(200,(HERE/'band.html').read_bytes(),'text/html; charset=utf-8')
            if route=='benchmark': return self.reply(200,(HERE/'benchmark.html').read_bytes(),'text/html; charset=utf-8')
            if route=='benchmark-data': return self.reply(200,(HERE/'benchmark-data.json').read_bytes(),'application/json; charset=utf-8')
            if route=='arena-leaderboard': return self.reply(200,(HERE/'arena-leaderboard.html').read_bytes(),'text/html; charset=utf-8')
            if route=='arena-leaderboard-data': return self.reply(200,(HERE/'arena-leaderboard-data.json').read_bytes(),'application/json; charset=utf-8')
            if route=='qualification': return self.reply(200,(HERE/'qualification.html').read_bytes(),'text/html; charset=utf-8')
            if route=='qualification-data': return self.reply(200,(HERE/'qualification-data.json').read_bytes(),'application/json; charset=utf-8')
            if route=='developer-intelligence': return self.reply(200,(HERE/'developer-intelligence.html').read_bytes(),'text/html; charset=utf-8')
            if route=='developer-intelligence-data': return self.reply(200,(HERE/'developer-intelligence-data.json').read_bytes(),'application/json; charset=utf-8')
            if route=='profile': return self.reply(200,{'mode':monitor.profile()})
            return self.reply(404,{'error':'Unknown route'})
        def do_POST(self):
            if not self.allowed() or self.headers.get('Content-Type')!='application/json': return self.reply(403,{'error':'Forbidden'})
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=4096: raise ValueError()
                data=json.loads(self.rfile.read(n)); route=urlsplit(self.path).path[len(token)+2:]
                if not isinstance(data,dict): raise ValueError()
                if route=='sessions':
                    with lock: result=registry.discover()
                    return self.reply(200,result)
                if route=='snapshot':
                    with lock: result=registry.snapshot(data.get('id'))
                    return self.reply(200,result)
                if route=='efficiency':
                    if set(data)-{'days','indexed'} or 'days' not in data or type(data.get('indexed',True)) is not bool: raise ValueError()
                    with lock: result=efficiency.report(data['days']) if data.get('indexed',True) else efficiency.report(data['days'],indexed=False)
                    return self.reply(200,result)
                if route=='profile': return self.reply(200,{'mode':monitor.set_profile(data.get('mode'))})
                if route=='shutdown':
                    self.reply(200,{'ok':True}); threading.Thread(target=self.server.shutdown,daemon=True).start(); return
                return self.reply(404,{'error':'Unknown route'})
            except (OSError,ValueError,TypeError): return self.reply(400,{'error':'Dados indisponíveis ou solicitação inválida. Atualize a lista e tente novamente.'})
    return Handler

def main():
    p=argparse.ArgumentParser(); p.add_argument('--no-browser',action='store_true'); a=p.parse_args()
    token=secrets.token_urlsafe(24)
    with ThreadingHTTPServer(('127.0.0.1',0),make_handler(token)) as server:
        url=f'http://127.0.0.1:{server.server_port}/{token}/'; print('Astra Lean Studio: '+url,flush=True)
        if not a.no_browser: webbrowser.open(url)
        try: server.serve_forever()
        except KeyboardInterrupt: pass
if __name__=='__main__': main()
