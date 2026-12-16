#!/usr/bin/env python3
"""Read-only preview of an explicitly selected text file. No networking or writes."""
import argparse
import hashlib
from collections import deque
import stat
from pathlib import Path
import re

DIAG = re.compile(r'\b(error|failed|failure|fatal|exception|traceback|warning|assertion|panic)\b', re.I)
CRITICAL = re.compile(r'\b(error|failed|failure|fatal|exception|traceback|assertion|panic)\b', re.I)

def preview(path, head=12, tail=20, hits=30):
    first,last=[],deque(maxlen=tail)
    critical_first,critical_last=[],deque(maxlen=hits//2)
    warnings=[]; count=total_hits=critical_hits=0
    with Path(path).open('r',encoding='utf-8',errors='replace') as f:
        for count,line in enumerate(f,1):
            line=line.rstrip('\r\n'); diagnostic=DIAG.search(line); critical=CRITICAL.search(line)
            if len(line)>500:
                line=line[:250]+' [line clipped; inspect original] '+line[-150:]
            item=(count,line)
            if count<=head: first.append(item)
            last.append(item)
            if diagnostic:
                total_hits+=1
                if critical:
                    critical_hits+=1
                    if len(critical_first)<(hits+1)//2: critical_first.append(item)
                    else: critical_last.append(item)
                elif len(warnings)<hits: warnings.append(item)
    # Preserve first/last critical matches before warnings consume the diagnostic budget.
    matches=dict(critical_first+list(critical_last))
    for n,line in warnings:
        if len(matches)>=hits: break
        matches[n]=line
    selected=dict(first+list(matches.items())+list(last))
    print(f'PREVIEW ONLY: {count} lines; {len(selected)} shown; {total_hits} diagnostic matches ({critical_hits} critical-pattern lines). Read original for complete evidence.')
    prev=0
    for num,line in sorted(selected.items()):
        if num>prev+1: print(f'... lines {prev+1}-{num-1} omitted ...')
        print(f'{num}: {line}');prev=num
    if prev<count: print(f'... lines {prev+1}-{count} omitted ...')

# Compact mode is intentionally opt-in; the original preview remains compatible.
RECOVERY = re.compile(r'\b(recover(?:ed|y)|resolv(?:ed|e)|retry|retried|succeeded|restored|cleared|rollback|rolled back)\b', re.I)
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_GROUPS = 4096


def compact(paths, max_bytes=2400, terms=(), *, return_manifest=False):
    """Bounded literal evidence; optional metadata supports a one-pass local Evidence Guard."""
    if not 1 <= len(paths) <= 8 or not 512 <= max_bytes <= 16000:
        raise ValueError('choose 1..8 files and 512..16000 output bytes')
    if len(terms) > 12 or any(not x or len(x) > 100 for x in terms):
        raise ValueError('choose up to 12 nonempty literal terms of at most 100 characters')
    terms = tuple(x.casefold() for x in terms)
    groups, summaries, sources = {}, [], []
    untracked = clipped = matching_occurrences = 0
    for i, path in enumerate(paths, 1):
        path = Path(path)
        before = path.stat()
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_FILE_BYTES:
            raise ValueError('regular files up to 64 MiB only; use native search for other inputs')
        n = hits = scanned = 0
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for n, raw in enumerate(stream, 1):
                scanned += len(raw)
                digest.update(raw)
                if scanned > MAX_FILE_BYTES:
                    raise ValueError('input exceeded scan limit')
                if b'\x00' in raw:
                    raise ValueError('binary input is not supported')
                line = raw.rstrip(b'\r\n').decode('utf-8', errors='strict')
                if not (DIAG.search(line) or RECOVERY.search(line) or any(x in line.casefold() for x in terms)):
                    continue
                hits += 1
                matching_occurrences += 1
                if len(raw) > 2048:
                    clipped += 1
                    continue
                key = (i, line)
                if key in groups:
                    group = groups[key]
                    group[1] = n
                    group[2] += 1
                elif len(groups) < MAX_GROUPS:
                    groups[key] = [n, n, 1]
                else:
                    untracked += 1
        after = path.stat()
        signature = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
        current_signature = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
        if signature != current_signature:
            raise ValueError('file changed during scan; no compact result returned')
        name = path.name.encode('unicode_escape').decode('ascii')[:64]
        summaries.append(f'F{i}={name}: {n} lines, {hits} matches')
        sources.append({
            'file_index': i, 'name': name, 'lines': n, 'matches': hits,
            'sha256': digest.hexdigest(),
            'signature': {'device': before.st_dev, 'inode': getattr(before, 'st_ino', 0),
                          'size': before.st_size, 'mtime_ns': before.st_mtime_ns},
        })
    prefix = 'COMPACT EVIDENCE (partial; inspect originals; F# = argument order)\n' + '\n'.join(summaries) + '\n'
    records, group_manifest = [], []
    for (i, line), (first, last, count) in groups.items():
        escaped = ''.join(c if c.isprintable() or c == '\t' else f'\\u{ord(c):04x}' for c in line)
        loc = f'F{i}:{first}' if count == 1 else f'F{i}:{first}..{last} x{count}'
        record = f'{loc} {escaped}\n'
        records.append(record)
        group_manifest.append({
            'file_index': i, 'first_line': first, 'last_line': last, 'count': count,
            'rendered_text_sha256': hashlib.sha256(escaped.encode('utf-8')).hexdigest(),
        })
    def footer(shown):
        return f'Groups shown {shown}/{len(records)}; omitted groups {len(records)-shown}; untracked matching lines {untracked}; long matching lines omitted {clipped}.\n'
    def size(value):
        return len(value.encode('utf-8'))
    if size(prefix + footer(0)) > max_bytes:
        raise ValueError('output budget too small for file summaries')
    body, used = [], size(prefix)
    for record in records:
        if used + size(record) + size(footer(0)) + 16 > max_bytes:
            continue
        body.append(record)
        used += size(record)
    result = prefix + ''.join(body) + footer(len(body))
    assert size(result) <= max_bytes
    if not return_manifest:
        return result
    manifest = {
        'schema_version': 1, 'sources': sources, 'groups': group_manifest,
        'matching_occurrences': matching_occurrences, 'expected_groups': len(group_manifest),
        'output_groups': len(body), 'untracked_matching_lines': untracked,
        'long_matching_lines_omitted': clipped, 'max_bytes': max_bytes,
    }
    return result, manifest


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('path',type=Path,nargs='+')
    for key,default in [('head',12),('tail',20),('hits',30)]: p.add_argument('--'+key,type=int,default=default,choices=range(0,201),metavar='0..200')
    p.add_argument('--compact',action='store_true'); p.add_argument('--max-bytes',type=int,default=2400); p.add_argument('--term',action='append',default=[])
    a=p.parse_args()
    try:
        if a.compact:
            import sys
            sys.stdout.buffer.write(compact(a.path,a.max_bytes,a.term).encode('utf-8'))
        elif len(a.path)==1 and not a.term and a.max_bytes==2400: preview(a.path[0],a.head,a.tail,a.hits)
        else: p.error('multiple files, terms and byte budgets require --compact')
    except (OSError,ValueError) as exc: p.exit(2,f'{exc}\n')
