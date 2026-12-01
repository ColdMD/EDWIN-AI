"""Tests for archives, encryption, memory, opt-in modules, and HTTP privilege checks."""
from __future__ import annotations
import json
import os
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.archive_tools import ArchiveError,create_archive,decrypt_edw,verify_archive,sha256
from backend.memory_store import MemoryStore
from backend.task_store import TaskStore
from backend.agent import offline_plan,validate_plan,PlanningError
from backend import biometrics
from server import app,TOKEN

API=TestClient(app,base_url='http://127.0.0.1:8765')
AUTH={'x-edwin-token':TOKEN,'Origin':'http://127.0.0.1:8765'}

@pytest.fixture
def source(tmp_path):
 root=tmp_path/'sample'
 (root/'folder'/'sub').mkdir(parents=True)
 (root/'folder'/'sub'/'hello.txt').write_text('hello EDWIN',encoding='utf8')
 (root/'a.csv').write_text('a,b\n1,2\n',encoding='utf8')
 return root

def test_archive_recursive_and_sidecars(source,tmp_path):
 out=tmp_path/'package.zip'
 m=create_archive(source,out,fmt='zip',threads=3)
 assert m['file_count']==2
 assert m['total_input_bytes']>0
 assert m['created_utc'].endswith('+00:00')
 assert m['archive_sha256']==sha256(out)
 assert verify_archive(out)['ok']
 with zipfile.ZipFile(out) as z:
  assert sorted(z.namelist())==['EDWIN_MANIFEST.json','a.csv','folder/sub/hello.txt']
  info=json.loads(z.read('EDWIN_MANIFEST.json'))
  assert info['file_count']==2
  assert all(len(f['sha256'])==64 for f in info['entries'])
 log=Path(str(out)+'.log.jsonl').read_text(encoding='utf8')
 assert 'file_added' in log and 'file_hashed' in log and 'completed' in log
 assert Path(str(out)+'.sha256').exists()
 assert Path(str(out)+'.manifest.json').exists()

def test_aes256_gcm_confidentiality_tamper_and_wrong_password(source,tmp_path):
 out=tmp_path/'protected.edw'
 create_archive(source,out,fmt='edw',password='strong password 🔐',threads=2)
 payload=out.read_bytes()
 assert payload.startswith(b'EDWINA01')
 assert b'hello EDWIN' not in payload
 assert verify_archive(out)['ok']
 dec=tmp_path/'restored.zip'
 decrypt_edw(out,dec,'strong password 🔐')
 with zipfile.ZipFile(dec) as z:assert z.read('folder/sub/hello.txt')==b'hello EDWIN'
 dec.unlink()
 with pytest.raises(ArchiveError,match='Wrong password|modified'):
  decrypt_edw(out,dec,'wrong password')
 assert not dec.exists()
 damaged=tmp_path/'tampered.edw'
 copy=bytearray(payload);copy[45]^=1;damaged.write_bytes(copy)
 with pytest.raises(ArchiveError,match='Wrong password|modified'):
  decrypt_edw(damaged,dec,'strong password 🔐')
 assert not dec.exists()

def test_archive_safety_invalid_configuration(source,tmp_path,monkeypatch):
 with pytest.raises(ArchiveError,match='password protection'):
  create_archive(source,tmp_path/'out.zip',fmt='zip',password='abc')
 with pytest.raises(ArchiveError,match='requires a nonempty password'):
  create_archive(source,tmp_path/'out.edw',fmt='edw')
 with pytest.raises(ArchiveError,match='Threads'):
  create_archive(source,tmp_path/'out.zip',threads=0)
 with pytest.raises(ArchiveError,match='outside'):
  create_archive(source,source/'inner.zip')
 monkeypatch.setattr('backend.archive_tools._find_7z',lambda:None)
 with pytest.raises(ArchiveError,match='7-Zip|Windows SFX'):
  create_archive(source,tmp_path/'out.exe',fmt='sfx')

def test_archive_outputs_are_never_overwritten(source,tmp_path):
 out=tmp_path/'existing.zip'
 out.write_bytes(b'keep archive')
 with pytest.raises(ArchiveError,match='already exists'):
  create_archive(source,out)
 assert out.read_bytes()==b'keep archive'

 sidecar_archive=tmp_path/'sidecar.zip'
 Path(str(sidecar_archive)+'.sha256').write_text('keep checksum',encoding='ascii')
 with pytest.raises(ArchiveError,match='already exists'):
  create_archive(source,sidecar_archive)
 assert Path(str(sidecar_archive)+'.sha256').read_text(encoding='ascii')=='keep checksum'

def test_decrypt_refuses_to_overwrite_or_replace_source(source,tmp_path):
 archive=tmp_path/'protected.edw'
 create_archive(source,archive,fmt='edw',password='strong password')
 existing=tmp_path/'existing.zip'
 existing.write_bytes(b'keep output')
 with pytest.raises(ArchiveError,match='already exists'):
  decrypt_edw(archive,existing,'strong password')
 assert existing.read_bytes()==b'keep output'
 with pytest.raises(ArchiveError,match='must differ'):
  decrypt_edw(archive,archive,'strong password')

def test_checksum_detects_modified_files(source,tmp_path):
 out=tmp_path/'out.zip';create_archive(source,out)
 with out.open('ab') as f:f.write(b'one byte')
 report=verify_archive(out)
 assert not report['ok'] and report['actual_sha256']!=report['expected_sha256']

def test_memory_fts_search_and_delete(tmp_path):
 db=MemoryStore(tmp_path/'notes.db')
 id_a=db.add('My college project is EDWIN voice assistant')
 id_b=db.add('A recipe about tomatoes and onions')
 assert any(x['id']==id_a for x in db.search('EDWIN'))
 assert len(db.list())==2
 assert db.delete(id_a)
 assert not db.search('EDWIN')
 assert not db.delete(id_a)
 assert db.list()[0]['id']==id_b

def test_task_store(tmp_path):
 store=TaskStore(tmp_path/'jobs.db')
 row={'id':'job123','status':'running','summary':'Launch Notepad','results':[]}
 store.save(row)
 row['status']='completed';row['results']=[{'ok':True}];store.save(row)
 assert store.list()[0]['status']=='completed'

def test_offline_archive_and_memory_tools():
 p=offline_plan('archive folder C:\\Users\\Name\\Documents as documents.zip')
 assert p['steps'][0]['tool']=='archive_folder'
 assert offline_plan('search memory for internship')['steps'][0]['tool']=='search_memory'
 validate_plan(p)
 with pytest.raises(PlanningError):
  validate_plan({'steps':[{'tool':'execute_powershell','args':{'cmd':'x'}}]})

def test_new_endpoints_token_and_memory():
 assert API.get('/memory/search?q=abc').status_code==403
 response=API.post('/memory/add',headers=AUTH,json={'text':'pytest advanced memory marker unique'})
 assert response.status_code==200,response.text
 identifier=response.json()['id']
 search=API.get('/memory/search?q=pytest%20advanced',headers=AUTH)
 assert search.status_code==200
 assert any(x['id']==identifier for x in search.json()['matches'])
 delete=API.delete('/memory/'+str(identifier),headers=AUTH)
 assert delete.status_code==200 and delete.json()['deleted']
 assert API.get('/agent/history',headers=AUTH).status_code==200

def test_audio_optional_modules_return_readable_errors(monkeypatch):
 from backend import speech_engine,neural_lipsync
 def no_piper(text):raise speech_engine.SpeechError('Piper not installed')
 monkeypatch.setattr(speech_engine,'piper_audio',no_piper)
 assert API.post('/speech/synthesize',headers=AUTH,json={'text':'Test'}).status_code==422
 assert API.post('/speech/synthesize',json={'text':'Test'}).status_code==403
 async def fake_edge(text,voice='en-GB-RyanNeural',rate='+0%',pitch='+0Hz'):
  if voice!='en-GB-RyanNeural':raise speech_engine.SpeechError('Unsupported voice')
  return b'ID3'+b'\x00'*60
 monkeypatch.setattr(speech_engine,'edge_neural_audio',fake_edge)
 assert API.post('/speech/edge',json={'text':'Test'}).status_code==403
 edge_ok=API.post('/speech/edge',headers=AUTH,json={'text':'Test','voice':'en-GB-RyanNeural'})
 assert edge_ok.status_code==200 and edge_ok.headers['content-type']=='audio/mpeg'
 assert API.post('/speech/edge',headers=AUTH,json={'text':'Test','voice':'bad'}).status_code==422
 monkeypatch.setattr(speech_engine,'transcribe_audio',lambda path,model='tiny',language=None:{'text':'open notepad','language':language or 'en-GB','segments':[]})
 tr=API.post('/speech/transcribe',headers=AUTH,files={'file':('voice.wav',b'RIFF\x24\x00\x00\x00WAVEfmt ', 'audio/wav')},data={'language':'en-GB'})
 assert tr.status_code==200 and tr.json()['text']=='open notepad'
 assert API.post('/speech/transcribe',files={'file':('voice.wav',b'RIFF', 'audio/wav')}).status_code==403
 monkeypatch.setattr(neural_lipsync,'configured',lambda:False)
 response=API.post('/lipsync/render',headers=AUTH,files={'file':('voice.wav',b'RIFF', 'audio/wav')})
 assert response.status_code==422

def test_face_gate_is_opt_in_and_approved_only(monkeypatch):
 from server import JOBS
 job=API.post('/agent/plan',headers=AUTH,json={'text':'open notepad'}).json()['job_id']
 monkeypatch.setattr(biometrics,'enabled',lambda:True)
 monkeypatch.setattr(biometrics,'verify',lambda:False)
 assert API.post('/agent/approve',headers=AUTH,json={'job_id':job}).status_code==403
 assert JOBS[job]['status']=='planned'
 API.post('/agent/cancel',headers=AUTH,json={'job_id':job})


def test_cli_parser_and_verify(source,tmp_path):
 from edwin_cli import build_parser,main
 parsed=build_parser().parse_args(['archive','create',str(source),str(tmp_path/'v.zip'),'--threads','8','--format','zip'])
 assert parsed.threads==8 and parsed.format=='zip'
 assert main(['archive','create',str(source),str(tmp_path/'v.zip')])==0
 assert main(['archive','verify',str(tmp_path/'v.zip')])==0
