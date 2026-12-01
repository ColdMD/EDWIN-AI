"""Persist approved-task outcomes locally for inspection after a restart."""
from __future__ import annotations
import datetime as dt
import json
import sqlite3
import threading
from pathlib import Path

class TaskStore:
 def __init__(self,path:Path):
  self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
  self.lock=threading.RLock()
  with self.conn() as c:c.execute('''CREATE TABLE IF NOT EXISTS jobs(
    id TEXT PRIMARY KEY, created_utc TEXT, status TEXT, summary TEXT, results_json TEXT, error TEXT)''')
 def conn(self):return sqlite3.connect(self.path,timeout=12)
 def save(self,row:dict):
  with self.lock,self.conn() as c:
   c.execute('''INSERT INTO jobs VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
    status=excluded.status, results_json=excluded.results_json,error=excluded.error''',
    (row['id'],dt.datetime.now(dt.timezone.utc).isoformat(),row['status'],row.get('summary','')[:300],
     json.dumps(row.get('results',[]),ensure_ascii=False,default=str)[:150000],row.get('error','')[:500]))
 def list(self,limit=30):
  with self.lock,self.conn() as c:
   c.row_factory=sqlite3.Row
   return [dict(r) for r in c.execute('''SELECT id,created_utc,status,summary,error FROM jobs ORDER BY created_utc DESC LIMIT ?''',(min(100,max(1,int(limit))),))]
