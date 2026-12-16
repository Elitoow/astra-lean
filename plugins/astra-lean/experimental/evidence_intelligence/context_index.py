"""Bounded incremental index. SQLite stores metadata and hashes only, never source bytes."""
from __future__ import annotations
import hashlib,os,sqlite3
from dataclasses import dataclass,asdict
from pathlib import Path

SKIP_DIRS={".git",".venv","venv","node_modules","__pycache__",".codex",".pytest_cache","Library","Temp","obj","bin"}
SCHEMA=2;MAX_FILES=10000;MAX_DB_BYTES=32*1024*1024;MAX_FILE_BYTES=4*1024*1024
@dataclass
class FileRecord:
    relative:str;size_bytes:int;line_count:int|None;sha256:str;suffix:str;mtime_ns:int;binary:bool=False

class ContextIndex:
    def __init__(self,database_path:Path|None=None):
        self.database_path=Path(database_path).resolve() if database_path is not None else None
        self._cache={}

    @staticmethod
    def _digest(path:Path,budget_left:int):
        digest=hashlib.sha256();newline_count=0;last_byte=b"";binary=False;read=0
        with path.open("rb") as stream:
            for chunk in iter(lambda:stream.read(256*1024),b""):
                read+=len(chunk)
                if read>budget_left:raise OverflowError("byte_budget")
                digest.update(chunk);binary=binary or b"\0" in chunk
                newline_count+=chunk.count(b"\n")
                if chunk:last_byte=chunk[-1:]
        return digest.hexdigest(),None if binary else newline_count+int(read>0 and last_byte!=b"\n"),binary,read

    def scan(self,root:Path,max_files:int=MAX_FILES,max_bytes:int=512*1024*1024,
             max_file_bytes:int=MAX_FILE_BYTES,max_db_bytes:int=MAX_DB_BYTES)->dict:
        root=Path(root).resolve(strict=True)
        if not root.is_dir():raise ValueError("root must be a directory")
        if not 1<=max_files<=MAX_FILES or max_bytes<0 or not 1<=max_file_bytes<=MAX_FILE_BYTES or not 4096<=max_db_bytes<=MAX_DB_BYTES:
            raise ValueError("resource limit out of range")
        db=self.database_path
        if db is not None:
            db.parent.mkdir(parents=True,exist_ok=True)
            if db.is_symlink() or db.is_relative_to(root):raise ValueError("index database must be a non-symlink outside the scanned root")
            if db.exists() and db.stat().st_size>max_db_bytes:raise ValueError("existing index database exceeds size limit")
        files=[];skipped=0
        for current,dirs,names in os.walk(root,followlinks=False):
            here=Path(current);kept=[]
            for name in dirs:
                child=here/name
                if name in SKIP_DIRS:continue
                if child.is_symlink():skipped+=1
                else:kept.append(name)
            dirs[:]=kept
            for name in names:
                path=here/name
                if path.is_symlink():skipped+=1
                else:files.append(path)
        files.sort(key=lambda p:p.relative_to(root).as_posix().casefold())
        file_count=len(files);partial=file_count>max_files;files=files[:max_files]
        if len(files)==0:pass
        conn=None;prior={}
        if db is not None:
            conn=sqlite3.connect(db,timeout=5,isolation_level=None)
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.execute("CREATE TABLE IF NOT EXISTS file_metadata(schema_version INTEGER NOT NULL, root TEXT NOT NULL, relative TEXT NOT NULL, size_bytes INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, sha256 TEXT NOT NULL, line_count INTEGER, suffix TEXT NOT NULL, binary INTEGER NOT NULL, PRIMARY KEY(root,relative))")
            if conn.execute("PRAGMA page_count").fetchone()[0]*conn.execute("PRAGMA page_size").fetchone()[0]>max_db_bytes:
                conn.close();raise ValueError("index database exceeds size limit")
            prior={r[0]:(r[1],r[2],r[3],r[4],r[5],r[6]) for r in conn.execute(
                "SELECT relative,size_bytes,mtime_ns,sha256,line_count,suffix,binary FROM file_metadata WHERE root=? AND schema_version=?",(str(root),SCHEMA))}
            conn.execute("BEGIN IMMEDIATE")
        records=[];bytes_read=0;reused=0;changed=[];seen=set();incomplete_reasons=[]
        for path in files:
            relative=path.relative_to(root).as_posix();seen.add(relative)
            try:before=path.stat()
            except OSError:skipped+=1;partial=True;incomplete_reasons.append("stat_error");continue
            if path.is_symlink():skipped+=1;partial=True;incomplete_reasons.append("unsafe_path");continue
            if before.st_size>max_file_bytes:skipped+=1;partial=True;incomplete_reasons.append("file_size_limit");continue
            old=prior.get(relative)
            if old is None and conn is None:
                cached=self._cache.get((str(root),relative))
                if cached:
                    r=cached[1];old=(r.size_bytes,r.mtime_ns,r.sha256,r.line_count,r.suffix,int(r.binary))
            signature=(before.st_size,before.st_mtime_ns)
            if bytes_read+before.st_size>max_bytes:partial=True;skipped+=1;incomplete_reasons.append("byte_budget");continue
            try:digest,line_count,binary,read=self._digest(path,max_bytes-bytes_read)
            except (OSError,OverflowError):skipped+=1;partial=True;incomplete_reasons.append("read_error_or_budget");continue
            bytes_read+=read
            try:after=path.stat()
            except OSError:skipped+=1;partial=True;incomplete_reasons.append("stat_error");continue
            if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns) or read!=before.st_size:
                skipped+=1;partial=True;incomplete_reasons.append("changed_during_read");continue
            record=FileRecord(relative,before.st_size,line_count,digest,path.suffix.lower(),before.st_mtime_ns,binary)
            records.append(record)
            if old and old[0]==before.st_size and old[2]==digest and old[3]==line_count and old[5]==int(binary):reused+=1
            else:changed.append(relative)
            if conn is None:self._cache[(str(root),relative)]=(signature,record)
            else:conn.execute("INSERT INTO file_metadata VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(root,relative) DO UPDATE SET schema_version=excluded.schema_version,size_bytes=excluded.size_bytes,mtime_ns=excluded.mtime_ns,sha256=excluded.sha256,line_count=excluded.line_count,suffix=excluded.suffix,binary=excluded.binary",
                (SCHEMA,str(root),relative,before.st_size,before.st_mtime_ns,digest,line_count,path.suffix.lower(),int(binary)))
        complete=not partial and skipped==0
        if conn is not None:
            if complete:
                for stale in set(prior)-seen:
                    conn.execute("DELETE FROM file_metadata WHERE root=? AND schema_version=? AND relative=?",(str(root),SCHEMA,stale))
            if conn.execute("PRAGMA page_count").fetchone()[0]*conn.execute("PRAGMA page_size").fetchone()[0]>max_db_bytes:
                conn.execute("ROLLBACK");conn.close()
                return {"schema_version":SCHEMA,"records":[],"files_discovered":file_count,"files_indexed":0,"files_reused":0,
                    "bytes_read":bytes_read,"skipped":len(files),"coverage":"partial","persistent":True,
                    "raw_contents_persisted":False,"query_blocked":False,"incomplete_reasons":["database_size_limit"],"database_bytes":db.stat().st_size}
            conn.execute("COMMIT");db_bytes=db.stat().st_size;conn.close()
            if db_bytes>max_db_bytes:raise RuntimeError("database file size exceeded its configured bound")
        return {"schema_version":SCHEMA,"records":[asdict(r) for r in records],"files_discovered":file_count,
            "files_indexed":len(records),"files_reused":reused,"files_rehashed":len(records),"files_changed":changed,
            "bytes_read":bytes_read,"skipped":skipped,"coverage":"complete" if complete else "partial",
            "persistent":db is not None,"database_bytes":db.stat().st_size if db is not None and db.exists() else 0,
            "raw_contents_persisted":False,"query_blocked":False,"incomplete_reasons":sorted(set(incomplete_reasons)),
            "invalidation":"SHA-256 recomputed for every indexed file; cache rows reused only when content digest and metadata agree"}
