"""Bounded local index of sanitized events, never raw logs. Explicit scan only."""
import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path

MAX_DB_BYTES = 64 * 1024 * 1024

class LedgerIndex:
    def __init__(self, path):
        self.path = Path(path)
        self.db = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.is_symlink():
            raise OSError('Index symlink refused')
        try:
            fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600); os.close(fd)
        except FileExistsError: pass
        self.db = sqlite3.connect(self.path, timeout=0.25)
        try:
            self.db.execute('PRAGMA foreign_keys=ON')
            self.db.execute('PRAGMA journal_mode=DELETE')
            pages = self.db.execute('PRAGMA page_size').fetchone()[0]
            self.db.execute(f'PRAGMA max_page_count={MAX_DB_BYTES//pages}')
            self.db.executescript('''CREATE TABLE IF NOT EXISTS files (key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, offset INTEGER NOT NULL, complete INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events (key TEXT NOT NULL REFERENCES files(key) ON DELETE CASCADE, pos INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY(key,pos)) WITHOUT ROWID;''')
            return self
        except BaseException:
            self.db.close(); raise

    def __exit__(self, *args):
        self.db.close()

    @staticmethod
    def fingerprint(st):
        fields = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
        if os.name != 'nt': fields += (st.st_ctime_ns,)
        return ':'.join(str(v) for v in fields)

    def records(self, path, counts, flags, start, max_seconds, max_bytes, max_line, project_event):
        """Reuse unchanged files; resume only unchanged snapshots. Modified files rebuild.
        Stat identity is not a cryptographic proof against deliberate timestamp spoofing.
        """
        key = hashlib.sha256(os.fsencode(os.path.abspath(path))).hexdigest()
        st = path.stat(); sig = self.fingerprint(st)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            prev = self.db.execute('SELECT fingerprint,offset,complete FROM files WHERE key=?',(key,)).fetchone()
            if not prev or prev[0] != sig:
                self.db.execute('DELETE FROM files WHERE key=?',(key,))
                self.db.execute('INSERT INTO files VALUES(?,?,0,0)',(key,sig))
                offset, complete = 0, False
            else:
                offset, complete = prev[1:]; counts['index_reused_files'] += 1
            if not complete and offset < st.st_size:
                file_start=time.monotonic(); file_budget=min(max_bytes-counts['bytes_read'],64*1024*1024); file_read=0
                with path.open('rb') as f:
                    if self.fingerprint(os.fstat(f.fileno())) != sig:
                        raise OSError('Rollout changed before read')
                    f.seek(offset)
                    while f.tell() < st.st_size:
                        if time.monotonic()-start > max_seconds or time.monotonic()-file_start > 0.9 or file_read >= file_budget:
                            flags.add('scan_bound'); break
                        pos=f.tell()
                        cap=min(max_line,st.st_size-pos,file_budget-file_read)
                        line=f.readline(cap); counts['bytes_read']+=len(line); file_read+=len(line)
                        if not line.endswith(b'\n'):
                            flags.add('partial_or_oversize_record' if cap==min(max_line,st.st_size-pos) else 'scan_bound'); break
                        row=project_event(line)
                        if row is not None:
                            self.db.execute('INSERT INTO events VALUES(?,?,?)',(key,pos,json.dumps(row,ensure_ascii=True,separators=(',',':'))))
                        offset=f.tell()
                    if self.fingerprint(os.fstat(f.fileno())) != sig or self.fingerprint(path.stat()) != sig:
                        raise OSError('Rollout changed during read')
                complete=offset==st.st_size
            elif offset==st.st_size: complete=True
            self.db.execute('UPDATE files SET offset=?,complete=? WHERE key=?',(offset,int(complete),key))
            self.db.commit()
        except BaseException:
            self.db.rollback(); raise
        if complete: counts['index_complete_files']+=1
        else: counts['partial_files']+=1; flags.add('index_incomplete')
        counts['index_files_consulted']+=1
        # Recheck identity before using persisted rows.
        if self.fingerprint(path.stat()) != sig: raise OSError('Rollout changed before replay')
        for (body,) in self.db.execute('SELECT body FROM events WHERE key=? ORDER BY pos',(key,)):
            yield json.loads(body)
