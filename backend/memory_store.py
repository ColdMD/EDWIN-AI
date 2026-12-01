"""Opt-in local searchable memory using SQLite and FTS5 if available."""
from __future__ import annotations
import datetime as dt
import sqlite3
import threading
from pathlib import Path

class MemoryStore:
 def __init__(self,path:Path):
  self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
  self.lock=threading.RLock()
  with self._conn() as c:
   c.execute('CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY AUTOINCREMENT, created_utc TEXT NOT NULL, kind TEXT NOT NULL, content TEXT NOT NULL)')
   try:
    c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(content, content='notes', content_rowid='id')")
    c.executescript('''CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN INSERT INTO notes_fts(rowid, content) VALUES (new.id,new.content); END;
    CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN INSERT INTO notes_fts(notes_fts,rowid,content) VALUES('delete',old.id,old.content); END;''')
    self.fts=True
   except sqlite3.OperationalError:self.fts=False
 def _conn(self):return sqlite3.connect(self.path,timeout=10)
 def add(self,text:str,kind='note')->int:
  text=text.strip()
  if not text or len(text)>12000:raise ValueError('Memory note must contain 1..12000 characters')
  with self.lock,self._conn() as c:
   cur=c.execute('INSERT INTO notes(created_utc,kind,content) VALUES(?,?,?)',
         (dt.datetime.now(dt.timezone.utc).isoformat(),kind[:48],text))
   return int(cur.lastrowid)
 def search(self,query:str,limit=10):
  query=query.strip()[:300];limit=max(1,min(50,int(limit)))
  if not query:return self.list(limit)
  with self.lock,self._conn() as c:
   c.row_factory=sqlite3.Row
   if self.fts:
    import re
    words=re.findall(r'\w+',query,flags=re.UNICODE)
    if words:
     expr=' OR '.join('"'+w.replace('"','')+'"' for w in words[:12])
     try:
      return [dict(r) for r in c.execute('SELECT notes.id,notes.created_utc,notes.kind,notes.content FROM notes_fts JOIN notes ON notes_fts.rowid=notes.id WHERE notes_fts MATCH ? ORDER BY rank LIMIT ?', (expr,limit))]
     except sqlite3.OperationalError:pass
   return [dict(r) for r in c.execute('SELECT id,created_utc,kind,content FROM notes WHERE content LIKE ? ORDER BY id DESC LIMIT ?',('%'+query.replace('%','')+'%',limit))]
 def list(self,limit=20):
  with self.lock,self._conn() as c:
   c.row_factory=sqlite3.Row
   return [dict(r) for r in c.execute('SELECT id,created_utc,kind,content FROM notes ORDER BY id DESC LIMIT ?', (max(1,min(100,int(limit))),))]
 def delete(self,note_id:int)->bool:
  with self.lock,self._conn() as c:
   return c.execute('DELETE FROM notes WHERE id=?',(int(note_id),)).rowcount>0
