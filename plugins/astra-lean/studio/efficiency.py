"""Bounded, explicitly requested local response ledger. No billing estimates or external calls."""
import datetime as dt
import hashlib
import json
import os
import re
import time
from collections import defaultdict
from pathlib import Path, PureWindowsPath
import monitor
import sqlite3
from ledger_index import LedgerIndex

MAX_BYTES = 256 * 1024 * 1024
MAX_FILES = 500
MAX_LINE = 16 * 1024 * 1024
MAX_RECORDS = 100_000
MAX_DISCOVERY = 10_000
MAX_DAYS = 4000
MAX_SECONDS = 5.0  # Cooperatively checked; individual filesystem reads can block.
KEYS = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'reasoning_output_tokens', 'total_tokens', 'cache_write_input_tokens')
MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,95}')
RESP = re.compile(r'[A-Za-z0-9_-]{1,200}')
UNKNOWN = 'Não informado'


def instant(value):
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        value = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return value.astimezone(dt.timezone.utc) if value.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def project_name(meta):
    cwd = meta.get('cwd')
    if not isinstance(cwd, str) or not cwd or len(cwd) > 4096:
        return ('unknown', UNKNOWN)
    p = PureWindowsPath(cwd) if '\\' in cwd or re.match(r'^[A-Za-z]:', cwd) else Path(cwd)
    label = ''.join(c for c in p.name if c.isprintable())[:80]
    if not label:
        return ('unknown', UNKNOWN)
    key = str(p).casefold() if isinstance(p, PureWindowsPath) else str(p)
    return (hashlib.sha256(key.encode('utf-8', 'surrogatepass')).hexdigest()[:12], label)


def strict_usage(obj):
    u = monitor.usage_fields(obj)
    if not u or any(u[k] is None for k in ('input_tokens', 'output_tokens', 'total_tokens')):
        return None
    if u['total_tokens'] != u['input_tokens'] + u['output_tokens']:
        return None
    return u


def aggregate(rows):
    # Unknown optional fields stay unknown for the whole aggregate, not zero.
    if not rows:
        return {'responses': 0, **{k: None for k in KEYS}, 'new_input_tokens': None, 'cache_percent': None}
    out = {'responses': len(rows)}
    for k in KEYS:
        values = [r['usage'][k] for r in rows]
        out[k] = sum(values) if all(v is not None for v in values) else None
    i, c = out['input_tokens'], out['cached_input_tokens']
    out['new_input_tokens'] = i-c if c is not None else None
    out['cache_percent'] = 100*c/i if c is not None and i else None
    return out


def raw_records(p, size, counts, flags, start):
    with p.open('rb') as f:
        end = min(size, f.seek(0,2)); f.seek(0)
        while f.tell() < end:
            if time.monotonic()-start > MAX_SECONDS:
                flags.add('scan_bound'); counts['partial_files'] += 1; break
            line = f.readline(min(MAX_LINE, end-f.tell())); counts['bytes_read'] += len(line)
            if not line.endswith(b'\n'):
                counts['partial_files'] += 1; flags.add('partial_or_oversize_record'); break
            row = decode_event(line)
            if row is not None: yield row


def decode_event(line):
    if not any(x in line for x in (b'"session_meta"',b'"token_usage_record"',b'"token_count"',b'"function_call"')): return None
    try: row=json.loads(line)
    except (ValueError, UnicodeError): return {'invalid':True}
    if not isinstance(row,dict) or not isinstance(row.get('payload'),dict): return None
    return row


def digest(value):
    return hashlib.sha256(value.encode('utf-8','surrogatepass')).hexdigest()


def project_event(line):
    """Allowlist fields for disk; no source, messages, full cwd or raw commands."""
    row=decode_event(line)
    if row is None: return None
    if row.get('invalid'): return {'invalid':True}
    kind,data=row.get('type'),row['payload']
    stamp=instant(row.get('timestamp'))
    r={'type':kind,'timestamp':stamp.isoformat() if stamp else None}
    if kind=='session_meta':
        thread=data.get('id'); r['project']=project_name(data)
        d={'id':thread if monitor.valid_thread_id(thread) else None}
    elif kind=='token_usage_record':
        ident=data.get('response_id'); owner=data.get('thread_id'); model=data.get('model')
        d={'response_id':digest(ident) if isinstance(ident,str) and RESP.fullmatch(ident) else None,
           'thread_id':owner if monitor.valid_thread_id(owner) else None,
           'model':model if isinstance(model,str) and MODEL.fullmatch(model) else None,
           'usage':strict_usage(data.get('usage'))}
    elif kind=='event_msg' and data.get('type')=='token_count':
        raw=data.get('rate_limits'); windows=monitor.limit_windows(raw); rate={}
        if windows:
            lid=raw.get('limit_id'); rate['limit_id']=lid if isinstance(lid,str) and MODEL.fullmatch(lid) else None
            for w in windows: rate[w['window']]={k:v for k,v in w.items() if k!='window'}
        d={'type':'token_count','rate_limits':rate}
    elif kind=='response_item' and data.get('type')=='function_call' and data.get('name')=='exec_command':
        # No command digests on disk; repeated-command diagnostics remain available in stateless mode.
        return None
    else: return None
    r['payload']=d; return r


def report(days=7, root=None, now=None, index_path=None, indexed=True):
    # Production Studio clicks opt in to local index; explicit root remains stateless unless requested.
    if indexed and index_path is None and root is None: index_path=monitor.state_dir()/'ledger-v1.sqlite3'
    if indexed and index_path is not None:
        try:
            with LedgerIndex(index_path) as idx: return _report(days,root,now,idx)
        except (OSError,sqlite3.Error):
            result=_report(days,root,now,None)
            result['flags']=sorted(set(result['flags'])|{'index_unavailable_stateless_fallback'})
            return result
    return _report(days,root,now,None)


def _report(days=7, root=None, now=None, index=None):
    if type(days) is not int or days not in (1, 7, 30):
        raise ValueError('Choose 1, 7 or 30 calendar days')
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        raise ValueError('Timezone required')
    today = now.astimezone().date()
    first = today - dt.timedelta(days=days-1)
    base = (Path(root) if root is not None else monitor.codex_home())/'sessions'
    start = time.monotonic()
    counts = dict(files_discovered=0, files_scanned=0, bytes_read=0, skipped_files=0,
                  invalid_records=0, partial_files=0, duplicate_responses=0, conflicting_responses=0,
                  missing_response_fields=0, inherited_records=0, legacy_files=0, unknown_model_responses=0,
                  repeated_exec_calls=0, exec_calls=0, limit_snapshots=0,
                  index_reused_files=0,index_complete_files=0,index_files_consulted=0)
    flags = set()
    files = []
    # Only dated session directories, no archive, databases, credentials or arbitrary paths.
    if base.is_dir() and not base.is_symlink():
        dirs = 0
        stop_discovery = False
        try:
            for year in base.glob('[0-9][0-9][0-9][0-9]'):
                if year.is_symlink() or not year.is_dir(): continue
                for month in year.glob('[0-9][0-9]'):
                    if month.is_symlink() or not month.is_dir(): continue
                    for day in month.glob('[0-9][0-9]'):
                        dirs += 1
                        if dirs > MAX_DAYS or time.monotonic()-start > MAX_SECONDS:
                            flags.add('discovery_bound'); stop_discovery = True; break
                        if day.is_symlink() or not day.is_dir(): continue
                        for p in day.glob('rollout-*.jsonl'):
                            counts['files_discovered'] += 1
                            if counts['files_discovered'] > MAX_DISCOVERY or time.monotonic()-start > MAX_SECONDS:
                                flags.add('discovery_bound'); stop_discovery = True; break
                            if not monitor.session_safe(p, base):
                                counts['skipped_files'] += 1; continue
                            try:
                                st = p.stat(); files.append((st.st_mtime, st.st_size, p))
                            except OSError:
                                counts['skipped_files'] += 1
                        if stop_discovery: break
                    if stop_discovery: break
                if stop_discovery: break
        except OSError: flags.add('discovery_error')
    else:
        flags.add('sessions_unavailable')
    files.sort(key=lambda x:(x[0],str(x[2])),reverse=True)
    seen = {}
    conflicts = set()
    limits = {}
    daily_limits = {}
    exec_seen = set()
    call_ids = set()
    for mtime, size, p in files:
        if counts['files_scanned'] >= MAX_FILES or (index is None and counts['bytes_read'] >= MAX_BYTES) or time.monotonic()-start > MAX_SECONDS or len(seen)+len(conflicts) >= MAX_RECORDS:
            flags.add('scan_bound'); break
        if index is None and size > MAX_BYTES-counts['bytes_read']:
            counts['skipped_files'] += 1; flags.add('byte_bound'); continue
        if not monitor.session_safe(p, base):
            counts['skipped_files'] += 1; continue
        found_response = found_legacy = False
        project = ('unknown', UNKNOWN); thread = None
        try:
            counts['files_scanned'] += 1
            stream = (index.records(p,counts,flags,start,MAX_SECONDS,MAX_BYTES,MAX_LINE,project_event)
                      if index is not None else raw_records(p,size,counts,flags,start))
            try:
                for row in stream:
                    if time.monotonic()-start > MAX_SECONDS or len(seen)+len(conflicts) >= MAX_RECORDS or len(call_ids)>=MAX_RECORDS:
                        flags.add('scan_bound'); counts['partial_files'] += 1; break
                    if row.get('invalid'): counts['invalid_records'] += 1; continue
                    kind, data = row.get('type'), row['payload']
                    if kind == 'session_meta' and thread is None:
                        thread = data.get('id') if monitor.valid_thread_id(data.get('id')) else None
                        project = tuple(row['project']) if index is not None else project_name(data)
                    stamp = instant(row.get('timestamp'))
                    within = stamp is not None and first <= stamp.astimezone().date() <= today and stamp <= now
                    if kind == 'token_usage_record':
                        found_response = True
                        ident = data.get('response_id'); u = strict_usage(data.get('usage'))
                        if not isinstance(ident,str) or not RESP.fullmatch(ident) or u is None or stamp is None:
                            counts['missing_response_fields'] += 1; continue
                        # Ignore copied parent records in child rollouts when ownership is explicit.
                        owner = data.get('thread_id')
                        if thread and monitor.valid_thread_id(owner) and owner != thread:
                            counts['inherited_records'] += 1; continue
                        model = data.get('model'); model = model if isinstance(model,str) and MODEL.fullmatch(model) else UNKNOWN
                        r = {'stamp':stamp, 'project':project, 'model':model, 'usage':u, 'thread':thread}
                        if ident in conflicts:
                            counts['duplicate_responses'] += 1; continue
                        old = seen.get(ident)
                        if old is not None:
                            counts['duplicate_responses'] += 1
                            if old['usage'] != u or (old['model'] != model and UNKNOWN not in (old['model'],model)):
                                counts['conflicting_responses'] += 1; conflicts.add(ident); del seen[ident]; continue
                            # Earliest timestamp; do not assign an unknown model by guessing from another turn.
                            if old['stamp'] <= stamp: continue
                        seen[ident] = r
                    elif kind == 'event_msg' and data.get('type') == 'token_count':
                        found_legacy = found_legacy or within
                        w = monitor.limit_windows(data.get('rate_limits'))
                        if within and w:
                            counts['limit_snapshots'] += 1
                            raw = data['rate_limits']; lid = raw.get('limit_id')
                            # Keep distinct sources and reset windows, no quota-delta calculation.
                            lid = lid if isinstance(lid,str) and MODEL.fullmatch(lid) else UNKNOWN
                            for win in w:
                                key = (lid, win['window'], win['window_minutes'])
                                if key not in limits or stamp > limits[key][0]: limits[key] = (stamp, win)
                                day_key = (stamp.astimezone().date().isoformat(), *key)
                                if day_key not in daily_limits or stamp > daily_limits[day_key][0]: daily_limits[day_key] = (stamp, win)
                    elif within and thread and kind == 'response_item' and data.get('type') == 'function_call' and data.get('name') == 'exec_command':
                        # Signal only: exact argument repetition in same thread; commands/arguments never returned or saved.
                        cid, args = data.get('call_id'), data.get('arguments')
                        if not isinstance(cid,str) or not RESP.fullmatch(cid) or not isinstance(args,str) or len(args)>65536: continue
                        if (thread,cid) in call_ids: continue
                        call_ids.add((thread,cid)); counts['exec_calls'] += 1
                        digest = hashlib.sha256(args.encode('utf-8','surrogatepass')).digest()
                        key = (thread,digest)
                        if key in exec_seen: counts['repeated_exec_calls'] += 1
                        exec_seen.add(key)
            finally:
                stream.close()
        except OSError:
            counts['skipped_files'] += 1; flags.add('read_error')
        if found_legacy and not found_response: counts['legacy_files'] += 1
    rows = [r for r in seen.values() if first <= r['stamp'].astimezone().date() <= today and r['stamp'] <= now]
    counts['unknown_model_responses'] = sum(r['model']==UNKNOWN for r in rows)
    by_day, by_project, by_model = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in rows:
        by_day[r['stamp'].astimezone().date().isoformat()].append(r)
        by_project[r['project']].append(r); by_model[r['model']].append(r)
    def ranked(groups, project=False):
        data = []
        for key, records in groups.items():
            row = {'label':key[1] if project else key, **aggregate(records)}
            if project: row['project_key'] = key[0]
            data.append(row)
        data.sort(key=lambda r:(-(r['total_tokens'] or 0),r['label']))
        return data[:50]
    if counts['skipped_files']: flags.add('skipped_files')
    if counts['legacy_files']: flags.add('legacy_cumulative_only')
    if counts['missing_response_fields'] or counts['conflicting_responses'] or counts['invalid_records']: flags.add('invalid_or_conflicting_records')
    if counts['unknown_model_responses']: flags.add('model_attribution_incomplete')
    return {'period_days':days, 'from_date':first.isoformat(), 'through_date':today.isoformat(),
            'generated_at':now.isoformat(), 'total':aggregate(rows),
            'days':[{'date':(first+dt.timedelta(days=i)).isoformat(), **aggregate(by_day.get((first+dt.timedelta(days=i)).isoformat(),[]))} for i in range(days)],
            'projects':ranked(by_project, True), 'models':ranked(by_model),
            'coverage':counts, 'flags':sorted(flags), 'index_enabled':index is not None, 'repeat_signal_available':index is None,
            'limits':[{'source':k[0], 'recorded_at':s.isoformat(), **w} for k,(s,w) in sorted(limits.items(),key=lambda v:str(v[0]))][:30],
            'daily_limits':[{'date':k[0], 'source':k[1], 'recorded_at':s.isoformat(), **w} for k,(s,w) in sorted(daily_limits.items(),key=lambda v:str(v[0]),reverse=True)][:180],
            'scope':'Local uncompressed active rollouts; unique recorded response usage only. Legacy cumulative counters excluded, archive/cloud/other devices and missing events not covered. Requested model labels, session root project; not account billing or measured savings. Indexed mode stores structured counts, hashed response identifiers, thread UUIDs and project labels locally; raw commands are not persisted and repetition signal is unavailable in indexed mode. Repeated commands in stateless mode are review candidates, not proof of waste.'}
