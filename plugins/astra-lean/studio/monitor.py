"""Read-only Codex rollout metrics, and explicit local profile preferences."""
import json, os, tempfile, datetime as dt, hashlib, re
from pathlib import PureWindowsPath
from pathlib import Path

MODES = ('off','economy','balanced','unrestricted')
FIELDS = ('input_tokens','cached_input_tokens','output_tokens','reasoning_output_tokens','total_tokens','cache_write_input_tokens')
MAX_TAIL = 8*1024*1024

def state_dir():
    return Path(os.environ.get('ASTRA_LEAN_HOME', str(Path.home()/'.astra-lean'))).expanduser()

def profile():
    try:
        mode=json.loads((state_dir()/'profile.json').read_text(encoding='utf-8')).get('mode')
        return mode if mode in MODES else 'balanced'
    except (OSError, ValueError, AttributeError): return 'balanced'

def set_profile(mode):
    if mode not in MODES: raise ValueError('Invalid profile')
    root=state_dir(); root.mkdir(parents=True, exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=root,prefix='.profile-')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f: json.dump({'mode':mode},f)
        os.replace(tmp,root/'profile.json')
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    return mode

def codex_home(): return Path(os.environ.get('CODEX_HOME',str(Path.home()/'.codex'))).expanduser()

def recent_sessions(root=None):
    """Bounded discovery, recent 14 calendar days only, no archive or credentials."""
    base=(Path(root) if root is not None else codex_home())/'sessions'
    if base.is_symlink(): return []
    files=[]
    for i in range(14):
        day=dt.date.today()-dt.timedelta(days=i)
        folder=base/f'{day.year:04d}'/f'{day.month:02d}'/f'{day.day:02d}'
        if any(p.is_symlink() for p in (folder,folder.parent,folder.parent.parent)): continue
        for p in folder.glob('rollout-*.jsonl'):
            try:
                if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(base.resolve()): continue
                files.append((p.stat().st_mtime,p))
            except OSError: continue
    return [p for _,p in sorted(files,reverse=True)[:30]]

def integer(v): return v if type(v) is int and v>=0 else None

def usage_fields(obj):
    if not isinstance(obj,dict): return None
    out={k:integer(obj.get(k)) for k in FIELDS}
    if all(v is None for v in out.values()): return None
    i,c,o,r=(out[k] for k in FIELDS[:4])
    if i is not None and c is not None and c>i: out['cached_input_tokens']=None
    if o is not None and r is not None and r>o: out['reasoning_output_tokens']=None
    return out

def limit_windows(obj):
    if not isinstance(obj,dict): return None
    windows=[]
    for key in ('primary','secondary'):
        w=obj.get(key)
        if not isinstance(w,dict): continue
        used=w.get('used_percent')
        if type(used) not in (int,float) or not 0<=used<=100: continue
        windows.append({'window':key,'used_percent':used,'window_minutes':integer(w.get('window_minutes')),'resets_at':integer(w.get('resets_at'))})
    return windows or None

def read_snapshot(path):
    """Latest cumulative snapshot, never sum repeated token_count events."""
    total=None; limits=None; usage_at=None; limits_at=None; context=None; bad=0; truncated=False
    with Path(path).open('rb') as f:
        size=f.seek(0,2)
        if size>MAX_TAIL:
            truncated=True; f.seek(size-MAX_TAIL); f.readline()
        else: f.seek(0)
        # Read only the initial size; a concurrent append is seen at next refresh.
        end=size
        while f.tell()<end:
            line=f.readline(min(end-f.tell(),MAX_TAIL))
            if not line.endswith(b'\n'): break # concurrent/incomplete record
            try: event=json.loads(line)
            except (ValueError,UnicodeError): bad+=1; continue
            if not isinstance(event,dict) or event.get('type')!='event_msg': continue
            p=event.get('payload')
            if not isinstance(p,dict) or p.get('type')!='token_count': continue
            timestamp=event.get('timestamp'); timestamp=timestamp if isinstance(timestamp,str) and len(timestamp)<=64 else None
            info=p.get('info')
            if isinstance(info,dict):
                t=usage_fields(info.get('total_token_usage'))
                if t is not None: total=t; usage_at=timestamp; context=integer(info.get('model_context_window'))
            w=limit_windows(p.get('rate_limits'))
            if w is not None: limits=w; limits_at=timestamp
    ratio=None
    if total and total['input_tokens'] and total['cached_input_tokens'] is not None:
        ratio=100*total['cached_input_tokens']/total['input_tokens']
    return {'usage':total,'usage_at':usage_at,'cache_percent':ratio,'context_window':context,'limits':limits,'limits_at':limits_at,'tail_only':truncated,'invalid_records':bad,'source':'Codex local rollout; cumulative snapshot, not billing or quota estimate'}

def list_sessions():
    return SessionRegistry().discover()


def session_key(path):
    return hashlib.sha256(os.fsencode(os.path.abspath(path))).hexdigest()

def session_label(path):
    # Only structured session metadata. Never read user messages for titles.
    try:
        with path.open('rb') as f:
            line=f.readline(256*1024)
        event=json.loads(line)
        payload=event.get('payload',{}) if event.get('type')=='session_meta' else {}
        cwd=payload.get('cwd')
        if isinstance(cwd,str) and cwd:
            project=PureWindowsPath(cwd).name if '\\' in cwd else Path(cwd).name
            project=''.join(c for c in project if c.isprintable())[:80]
            if project: return project+' · '+path.stem[-8:]
    except (OSError,ValueError,AttributeError,TypeError): pass
    return 'Sessão · '+path.stem[-8:]

class SessionRegistry:
    """Opaque stable handles, shared discovery cannot reassign another view's selection."""
    def __init__(self): self.paths={}
    def discover(self):
        rows=[]
        for p in recent_sessions():
            try:
                key=session_key(p)
                rows.append({'id':key,'label':session_label(p),'modified':p.stat().st_mtime})
                self.paths[key]=p
            except OSError: continue
        # Expired selections fail explicitly instead of selecting a different file.
        while len(self.paths)>256: self.paths.pop(next(iter(self.paths)))
        return rows
    def snapshot(self,key):
        if not isinstance(key,str) or key not in self.paths: raise ValueError('Select listed session first')
        p=self.paths[key]; base=codex_home()/'sessions'
        if any(q.is_symlink() for q in (p,p.parent,p.parent.parent,p.parent.parent.parent,base)) or not p.resolve().is_relative_to(base.resolve()):
            raise ValueError('Session path refused')
        return read_snapshot(p)


# Only exact, host-supplied UUIDs are accepted; never infer from recency or cwd.
THREAD_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
INDEX_TAIL = 2 * 1024 * 1024

def valid_thread_id(value):
    return isinstance(value, str) and THREAD_ID.fullmatch(value) is not None

def session_meta_id(path):
    try:
        with path.open('rb') as f:
            line = f.readline(256 * 1024)
        if not line.endswith(b'\n'): return None
        record = json.loads(line)
        if record.get('type') == 'session_meta':
            value = record.get('payload', {}).get('id')
            return value if valid_thread_id(value) else None
    except (OSError, ValueError, AttributeError, TypeError): pass
    return None

def session_safe(path, base):
    try:
        return (not any(p.is_symlink() for p in (path, path.parent, path.parent.parent, path.parent.parent.parent, base))
                and path.is_file() and path.resolve().is_relative_to(base.resolve()))
    except OSError: return False

def find_thread_file(base, thread_id):
    # Discover exact suffix across dated directories, including older resumed chats.
    # Refuse ambiguity, excessive traversal and paths outside the sessions root.
    if not valid_thread_id(thread_id) or base.is_symlink() or not base.is_dir(): return None
    matches = []
    days = 0
    try:
        for year in base.glob('[0-9][0-9][0-9][0-9]'):
            if year.is_symlink() or not year.is_dir() or not year.resolve().is_relative_to(base.resolve()): continue
            for month in year.glob('[0-9][0-9]'):
                if month.is_symlink() or not month.is_dir() or not month.resolve().is_relative_to(base.resolve()): continue
                for day in month.glob('[0-9][0-9]'):
                    if day.is_symlink() or not day.is_dir() or not day.resolve().is_relative_to(base.resolve()): continue
                    days += 1
                    if days > 4000: return None
                    for p in day.glob('rollout-*-' + thread_id + '.jsonl'):
                        if session_safe(p, base) and session_meta_id(p) == thread_id:
                            matches.append(p)
                            if len(matches) > 1: return None
    except OSError: return None
    return matches[0] if len(matches) == 1 else None

def thread_title(root, thread_id):
    # Codex's structured title index only; never parse messages for a title.
    # Long strings (which can be entire prompts) are not returned.
    path = root / 'session_index.jsonl'
    if not valid_thread_id(thread_id) or path.is_symlink(): return None
    title = None
    try:
        with path.open('rb') as f:
            size = f.seek(0, 2)
            f.seek(max(0, size - INDEX_TAIL))
            if size > INDEX_TAIL: f.readline()
            while f.tell() < size:
                line = f.readline(min(size - f.tell(), INDEX_TAIL))
                if not line.endswith(b'\n'): break
                try: row = json.loads(line)
                except (ValueError, UnicodeError): continue
                if not isinstance(row, dict) or row.get('id') != thread_id: continue
                value = row.get('thread_name')
                title = value.strip() if isinstance(value, str) and len(value) <= 120 and value.isprintable() else None
    except OSError: return None
    return title or None

class CurrentThread:
    """Per-call host binding, not a mutable 'last active' global selection."""
    def __init__(self): self.paths = {}
    def snapshot(self, meta):
        thread_id = meta.get('threadId') if isinstance(meta, dict) else None
        if not valid_thread_id(thread_id): return {'state': 'no_host_id'}
        root = codex_home(); base = root / 'sessions'; key = (str(root), thread_id)
        path = self.paths.get(key)
        if path is None or not session_safe(path, base) or session_meta_id(path) != thread_id:
            self.paths.pop(key, None)
            path = find_thread_file(base, thread_id)
            if path is None: return {'state': 'no_exact_session'}
            self.paths[key] = path
            while len(self.paths) > 64: self.paths.pop(next(iter(self.paths)))
        try:
            data = read_snapshot(path)
            if not session_safe(path, base) or session_meta_id(path) != thread_id:
                self.paths.pop(key, None)
                return {'state': 'no_exact_session'}
        except OSError:
            self.paths.pop(key, None)
            return {'state': 'no_exact_session'}
        return {'state': 'matched', 'label': thread_title(root, thread_id) or session_label(path),
                'session_suffix': thread_id[-8:], 'snapshot': data, 'mode': profile()}
