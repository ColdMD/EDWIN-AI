"""Local EDWIN Windows Companion. Launch with START_EDWIN.bat (Windows).
Bind loopback only; require a per-launch secret and matching Origin for privileged requests.
"""
from __future__ import annotations
import json
import ipaddress
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
import secrets
import socket
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, urlsplit

import requests

from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from backend.actions import BASE, OUTPUTS, TOOLS, BrowserSession, do_action
from backend.agent import make_plan, PlanningError, requires_confirmation
from backend.internet import answer_screen_query, answer_without_key
from backend.memory_store import MemoryStore
from backend.task_store import TaskStore
from backend import biometrics, speech_engine, neural_lipsync

app=FastAPI(title='EDWIN Local Companion', docs_url=None, redoc_url=None, openapi_url=None)
TOKEN=secrets.token_urlsafe(32)
JOBS: dict[str,dict]={}
JOBS_LOCK=threading.Lock()
EXECUTION_LOCK=threading.Lock()
PORT=int(os.getenv('EDWIN_PORT','0'))
HOST='127.0.0.1'
DATA=Path(os.getenv('EDWIN_DATA_DIR',Path.home()/'.edwin-assistant'))
MEMORY=MemoryStore(DATA/'memory.sqlite3')
TASK_HISTORY=TaskStore(DATA/'tasks.sqlite3')
WORKERS=ThreadPoolExecutor(max_workers=2,thread_name_prefix='edwin-agent')

class PlanRequest(BaseModel):
    text: str=Field(min_length=1,max_length=12000)
    gemini_key: str=Field(default='',max_length=400)
    model: str=Field(default='',max_length=100)
    persona: str=Field(default='',max_length=1200)

class JobRequest(BaseModel):
    job_id: str=Field(min_length=10,max_length=80)

class GeminiProxyRequest(BaseModel):
    api_key: str=Field(min_length=1,max_length=400)
    path: str=Field(min_length=1,max_length=2400)
    method: Literal['GET','POST']='GET'
    payload: dict|None=None

class VoiceStudioRequest(BaseModel):
    endpoint: str=Field(min_length=1,max_length=2048)
    api_key: str=Field(default='',max_length=400)
    model: str=Field(min_length=1,max_length=200)
    voice: str=Field(min_length=1,max_length=200)
    input: str=Field(min_length=1,max_length=4000)
    response_format: Literal['wav','mp3','opus','aac','flac']='wav'
    speed: float=Field(default=1,ge=0.25,le=4)


def _has_module(name):
    import importlib.util
    return importlib.util.find_spec(name) is not None

def protect(req: Request):
    host=req.headers.get('host','').split(':')[0].strip('[]').lower()
    if host not in ('localhost','127.0.0.1'):
        raise HTTPException(403,'Localhost only')
    origin=req.headers.get('origin')
    if origin:
        try:
            from urllib.parse import urlsplit
            parsed=urlsplit(origin)
            if parsed.scheme!='http' or parsed.hostname not in ('127.0.0.1','localhost'):
                raise HTTPException(403,'Cross-origin requests are blocked')
        except ValueError:
            raise HTTPException(403,'Invalid origin')
    token=req.headers.get('x-edwin-token','')
    if not secrets.compare_digest(token,TOKEN):
        raise HTTPException(403,'Invalid or missing EDWIN local session token')


def _read_limited_response(response,limit:int)->bytes:
    content=bytearray()
    for chunk in response.iter_content(chunk_size=64*1024):
        if not chunk:continue
        content.extend(chunk)
        if len(content)>limit:
            raise HTTPException(502,'Provider response exceeded the size limit')
    return bytes(content)


@app.post('/gemini/proxy')
def gemini_proxy(body:GeminiProxyRequest,req:Request):
    protect(req)
    path=body.path
    if body.method=='GET':
        parsed_path=urlsplit(path)
        if parsed_path.path!='models':
            raise HTTPException(400,'Unsupported Gemini API path')
        try:query=parse_qs(parsed_path.query,strict_parsing=True)
        except ValueError as exc:raise HTTPException(400,'Invalid Gemini model-list query') from exc
        if set(query)-{'pageSize','pageToken'} or any(len(values)!=1 for values in query.values()):
            raise HTTPException(400,'Unsupported Gemini model-list query')
        if 'pageSize' in query and (not query['pageSize'][0].isdigit() or not 1<=int(query['pageSize'][0])<=1000):
            raise HTTPException(400,'Invalid Gemini page size')
        if 'pageToken' in query and (not query['pageToken'][0] or len(query['pageToken'][0])>2048):
            raise HTTPException(400,'Invalid Gemini page token')
        if body.payload is not None:raise HTTPException(400,'GET requests cannot include a payload')
    else:
        if not re.fullmatch(r'models/gemini-[A-Za-z0-9._-]{1,120}:generateContent',path):
            raise HTTPException(400,'Unsupported Gemini API path')
        if body.payload is None:raise HTTPException(400,'Gemini generation payload is required')
        if len(json.dumps(body.payload,ensure_ascii=False))>150000:
            raise HTTPException(413,'Gemini request payload is too large')
    try:
        upstream=requests.request(
            body.method,'https://generativelanguage.googleapis.com/v1beta/'+path,
            headers={'x-goog-api-key':body.api_key,'Content-Type':'application/json'},
            json=body.payload,timeout=(8,90),allow_redirects=False,stream=True)
        try:
            content=_read_limited_response(upstream,2_000_000)
            if upstream.is_redirect:
                raise HTTPException(502,'Gemini returned an unexpected redirect')
            try:payload=json.loads(content) if content else {}
            except json.JSONDecodeError:raise HTTPException(502,'Gemini returned an invalid response')
            return JSONResponse(payload,status_code=upstream.status_code,headers={'Cache-Control':'no-store'})
        finally:
            upstream.close()
    except requests.RequestException as exc:
        raise HTTPException(502,'Could not reach Google Gemini: '+str(exc)[:180]) from exc


def _validate_voice_endpoint(raw:str)->str:
    try:parsed=urlsplit(raw)
    except ValueError as exc:raise HTTPException(422,'Invalid VoiceStudio endpoint') from exc
    if (parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or not parsed.path.rstrip('/').lower().endswith('/v1/audio/speech')):
        raise HTTPException(422,'Use a VoiceStudio /v1/audio/speech endpoint without credentials or URL parameters')
    host=parsed.hostname.rstrip('.').lower()
    local=host=='localhost'
    try:
        address=ipaddress.ip_address(host)
        local=address.is_loopback
        if not local and not address.is_global:raise HTTPException(422,'VoiceStudio endpoint must use a public HTTPS host or localhost')
    except ValueError:
        if not local:
            try:
                addresses={ipaddress.ip_address(item[4][0].split('%')[0]) for item in socket.getaddrinfo(host,parsed.port or 443,type=socket.SOCK_STREAM)}
            except (OSError,ValueError) as exc:raise HTTPException(422,'VoiceStudio host could not be resolved safely') from exc
            if not addresses or any(not address.is_global for address in addresses):
                raise HTTPException(422,'VoiceStudio endpoint must resolve only to public IP addresses')
    if parsed.scheme=='http' and not local:raise HTTPException(422,'Remote VoiceStudio endpoints must use HTTPS')
    return raw


@app.post('/voice/voicestudio')
def voicestudio_synthesize(body:VoiceStudioRequest,req:Request):
    protect(req)
    endpoint=_validate_voice_endpoint(body.endpoint)
    local=(urlsplit(endpoint).hostname or '').rstrip('.').lower() in ('localhost','127.0.0.1','::1')
    if not body.api_key and not local:raise HTTPException(422,'VoiceStudio API key is required for remote endpoints')
    try:
        upstream=requests.post(endpoint,
            headers={'Authorization':'Bearer '+(body.api_key or 'local'),'Content-Type':'application/json'},
            json={'model':body.model,'voice':body.voice,'input':body.input,
                  'response_format':body.response_format,'speed':body.speed},
            timeout=(8,90),allow_redirects=False,stream=True)
        try:
            content=_read_limited_response(upstream,25_000_000)
            if upstream.is_redirect:raise HTTPException(502,'VoiceStudio returned an unexpected redirect')
            return Response(content,status_code=upstream.status_code,
                media_type=upstream.headers.get('content-type','application/octet-stream').split(';',1)[0],
                headers={'Cache-Control':'no-store'})
        finally:
            upstream.close()
    except requests.RequestException as exc:
        raise HTTPException(502,'Could not reach VoiceStudio: '+str(exc)[:180]) from exc


def _prune():
    older=time.time()-3600
    for k in list(JOBS):
        if JOBS[k].get('created',0)<older and JOBS[k].get('status')!='running':
            JOBS.pop(k,None)


@app.get('/')
def home(req:Request):
    if req.url.hostname not in ('127.0.0.1','localhost'):
        raise HTTPException(403,'Localhost only')
    html=(BASE/'ui'/'index.html').read_text(encoding='utf-8')
    # The token is injected at launch and is NEVER written to a file or network service.
    html=html.replace('/* EDWIN_LOCAL_SESSION_TOKEN */','window.EDWIN_LOCAL_TOKEN='+json.dumps(TOKEN)+';')
    return HTMLResponse(html,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
                                      'Referrer-Policy':'no-referrer','X-Frame-Options':'DENY'})


@app.get('/health')
def health(req:Request):
    if req.url.hostname not in ('127.0.0.1','localhost'):raise HTTPException(403,'Localhost only')
    return {'ok':True,'platform':os.name,'tools':len(TOOLS),'version':'3.0', 'local_memory':True, 'whisper_available':_has_module('faster_whisper'),
            'biometric_enabled':biometrics.enabled(), 'wav2lip_ready':neural_lipsync.configured()}


@app.get('/system')
def system(req:Request):
    protect(req)
    try:
        import psutil
        return {'cpu':round(psutil.cpu_percent(interval=.05)), 'memory':round(psutil.virtual_memory().percent),
                'platform':'WINDOWS' if os.name=='nt' else os.name.upper(), 'automation_ready':os.name=='nt'}
    except Exception as exc:
        return {'cpu':None,'memory':None,'platform':os.name.upper(),'error':str(exc)}


@app.get('/output/{filename}')
def get_output(filename:str,req:Request):
    protect(req)
    path=(OUTPUTS/filename).resolve()
    if path.parent!=OUTPUTS.resolve() or not path.is_file():raise HTTPException(404,'Not found')
    return FileResponse(path,headers={'Cache-Control':'no-store'})


@app.post('/agent/plan')
def plan(body:PlanRequest,req:Request):
    protect(req)
    try:
        proposal=make_plan(body.text,body.gemini_key.strip(),body.model.strip(),body.persona)
    except PlanningError as exc:
        return JSONResponse({'error':str(exc)},status_code=422)
    job_id=uuid.uuid4().hex
    row={'id':job_id,'created':time.time(),'status':'planned','summary':proposal['summary'],
         'steps':proposal['steps'],'answer':proposal['answer'],'results':[],'error':'', 'cancel':threading.Event()}
    with JOBS_LOCK:
        _prune();JOBS[job_id]=row
    return {'job_id':job_id,'status':'needs_approval' if row['steps'] else 'answered',
            'summary':row['summary'],'steps':row['steps'],'answer':row['answer'],
            'requires_confirmation':requires_confirmation(row['steps'])}


def execute(row:dict):
    # Only one active desktop task at a time, to avoid competing keyboard/mouse inputs.
    EXECUTION_LOCK.acquire()
    if row['cancel'].is_set():
        with JOBS_LOCK:
            row['status']='cancelled'
        EXECUTION_LOCK.release();TASK_HISTORY.save(row);return
    browser=BrowserSession()
    try:
        with JOBS_LOCK:
            row['status']='running'
        for idx,step in enumerate(row['steps']):
            if row['cancel'].is_set():
                with JOBS_LOCK:
                    row['status']='cancelled'
                break
            with JOBS_LOCK:
                row['step_index']=idx
            try:
                result=do_action(step['tool'],step['args'],browser)
                with JOBS_LOCK:
                    row['results'].append({'step':idx+1,'tool':step['tool'],'ok':True,'result':result})
            except Exception as exc:
                with JOBS_LOCK:
                    row['results'].append({'step':idx+1,'tool':step['tool'],'ok':False,'error':str(exc)[:300]})
                    row['status']='failed';row['error']=str(exc)[:300]
                break
        else:
            with JOBS_LOCK:
                row['status']='completed'
    finally:
        browser.close()
        EXECUTION_LOCK.release()
        TASK_HISTORY.save(row)


@app.post('/agent/approve')
def approve(body:JobRequest,req:Request):
    protect(req)
    with JOBS_LOCK:
        row=JOBS.get(body.job_id)
        if row is None:raise HTTPException(404,'Plan expired or not found')
        if row['status']!='planned' or not row['steps']:
            raise HTTPException(409,'Plan was already handled')
        if time.time()-row['created']>1800:raise HTTPException(410,'Approval window expired')
        if biometrics.enabled():
            try:
                if not biometrics.verify():raise HTTPException(403,'Facial verification did not match. Task remains unapproved.')
            except biometrics.BiometricError as exc:
                raise HTTPException(412,str(exc)) from exc
        row['status']='queued'
    # Running jobs continue in the local server while the browser is minimized.
    # Every task is still explicitly approved and can be cancelled between steps.
    TASK_HISTORY.save(row)
    WORKERS.submit(execute,row)
    return {'status':'queued','job_id':body.job_id}


@app.post('/agent/cancel')
def cancel(body:JobRequest,req:Request):
    protect(req)
    with JOBS_LOCK:
        row=JOBS.get(body.job_id)
        if row is None:raise HTTPException(404,'Unknown task')
        row['cancel'].set()
        if row['status'] in ('planned','queued'):row['status']='cancelled'
        TASK_HISTORY.save(row)
    return {'status':row['status']}


@app.get('/agent/status/{job_id}')
def status(job_id:str,req:Request):
    protect(req)
    with JOBS_LOCK:
        row=JOBS.get(job_id)
        if row is None:raise HTTPException(404,'Unknown task')
        snapshot={k:row.get(k) for k in ('id','status','summary','step_index','steps','results','error','answer')}
        snapshot['results']=list(snapshot.get('results') or [])
        snapshot['steps']=list(snapshot.get('steps') or [])
        return snapshot


class MemoryInput(BaseModel):
    text: str=Field(min_length=1,max_length=12000)
    kind: str=Field(default='user_note',max_length=48)

class AssistantQueryRequest(BaseModel):
    text: str=Field(min_length=1,max_length=4000)
    history: list[dict]=Field(default_factory=list,max_length=12)

class ScreenAnalyzeRequest(BaseModel):
    question: str=Field(default='Describe what is on my screen.',max_length=2000)
    window_title: str=Field(default='',max_length=180)
    gemini_key: str=Field(default='',max_length=400)
    model: str=Field(default='',max_length=100)

@app.post('/assistant/reply')
def assistant_reply(body:AssistantQueryRequest,req:Request):
    protect(req)
    return answer_without_key(body.text,memory_store=MEMORY,history=body.history)

@app.post('/screen/analyze')
def screen_analyze(body:ScreenAnalyzeRequest,req:Request):
    protect(req)
    from backend.screen_vision import capture_screen_context
    try:
        ctx=capture_screen_context(body.window_title)
    except Exception as exc:
        raise HTTPException(422,str(exc)) from exc
    return answer_screen_query(body.question,ctx,gemini_key=body.gemini_key.strip(),model=body.model.strip())

@app.post('/memory/add')
def add_memory(body:MemoryInput,req:Request):
    protect(req)
    return {'id':MEMORY.add(body.text,body.kind),'stored_locally':True}

@app.get('/memory/search')
def search_memory(req:Request,q:str='',limit:int=10):
    protect(req)
    return {'matches':MEMORY.search(q,limit)}

@app.get('/memory/list')
def list_memory(req:Request,limit:int=20):
    protect(req)
    return {'notes':MEMORY.list(limit)}

@app.delete('/memory/{note_id}')
def delete_memory(note_id:int,req:Request):
    protect(req)
    return {'deleted':MEMORY.delete(note_id)}

@app.get('/agent/history')
def agent_history(req:Request,limit:int=30):
    protect(req)
    return {'jobs':TASK_HISTORY.list(limit)}

@app.post('/speech/transcribe')
async def whisper_transcribe(req:Request,file:UploadFile=File(...),model:str=Form('tiny'),language:str=Form('')):
    protect(req)
    raw=await file.read(25_000_001)
    if len(raw)>25_000_000:raise HTTPException(413,'Audio upload must be 25 MB or smaller')
    mime=(file.content_type or '').split(';')[0].lower().strip()
    if mime not in ('audio/wav','audio/x-wav','audio/webm','audio/ogg','audio/mpeg','audio/mp4','application/octet-stream'):
        raise HTTPException(415,'Unsupported audio file type')
    suffix='.webm' if 'webm' in (file.content_type or '') else '.wav' if 'wav' in (file.content_type or '') else '.mp3'
    with tempfile.TemporaryDirectory(prefix='edwin-whisper-') as temp:
        src=Path(temp)/('sample'+suffix);src.write_bytes(raw)
        try:return speech_engine.transcribe_audio(src,model=model,language=language or None)
        except speech_engine.SpeechError as exc:raise HTTPException(422,str(exc)) from exc

class SynthesisRequest(BaseModel):
    text: str=Field(min_length=1,max_length=4000)

class EdgeSpeechRequest(BaseModel):
    text: str=Field(min_length=1,max_length=4000)
    voice: str=Field(default='en-GB-RyanNeural',min_length=5,max_length=80)
    rate: str=Field(default='+0%',min_length=2,max_length=12)
    pitch: str=Field(default='+0Hz',min_length=3,max_length=12)

@app.post('/speech/synthesize')
def synthesize_speech(body:SynthesisRequest,req:Request):
    protect(req)
    try:wav=speech_engine.piper_audio(body.text)
    except speech_engine.SpeechError as exc:raise HTTPException(422,str(exc)) from exc
    return Response(wav,media_type='audio/wav',headers={'Cache-Control':'no-store'})

@app.post('/speech/edge')
async def synthesize_edge_speech(body:EdgeSpeechRequest,req:Request):
    protect(req)
    try:mp3=await speech_engine.edge_neural_audio(body.text,voice=body.voice,rate=body.rate,pitch=body.pitch)
    except speech_engine.SpeechError as exc:raise HTTPException(422,str(exc)) from exc
    return Response(mp3,media_type='audio/mpeg',headers={'Cache-Control':'no-store'})

@app.post('/lipsync/render')
async def lipsync_render(req:Request,file:UploadFile=File(...)):
    protect(req)
    raw=await file.read(25_000_001)
    if len(raw)>25_000_000:raise HTTPException(413,'Audio upload must be 25 MB or smaller')
    if not neural_lipsync.configured():
        raise HTTPException(422,'Wav2Lip not configured; see docs/DEVELOPER_GUIDE.md')
    import uuid as _uuid
    with tempfile.TemporaryDirectory(prefix='edwin-lipsync-') as temp:
        src=Path(temp)/('audio.wav' if 'wav' in (file.content_type or '') else 'audio.mp3')
        src.write_bytes(raw)
        target=OUTPUTS/('lip_'+_uuid.uuid4().hex[:12]+'.mp4')
        try:neural_lipsync.render(src,target)
        except neural_lipsync.LipSyncError as exc:raise HTTPException(422,str(exc)) from exc
    return {'video_url':'/output/'+target.name,'note':'Wav2Lip batch output; not true real-time streaming'}

def select_port() -> int:
    if PORT:return PORT
    with socket.socket() as sock:
        sock.bind((HOST,0));return sock.getsockname()[1]

class DesktopWindowApi:
    """Controller for desktop window operations without exposing Window internals to JS."""

    def __init__(self):
        self.window=None

    def toggle_fullscreen(self):
        if self.window is None:
            raise RuntimeError('Desktop window is not ready.')
        self.window.toggle_fullscreen()
        native=getattr(self.window,'native',None)
        if native is not None and hasattr(native,'is_fullscreen'):
            return bool(native.is_fullscreen)
        return None


class _DesktopJsBridge:
    """Minimal JS-exposed API so pywebview skips recursive Window/WinForms introspection."""

    def __init__(self, controller: DesktopWindowApi):
        self._controller=controller

    def toggle_fullscreen(self):
        return self._controller.toggle_fullscreen()


def _grant_local_mic_permission(window, expected_origin: str) -> None:
    """Grant Edge WebView2 microphone permission for the local EDWIN loopback origin only."""
    try:
        from Microsoft.Web.WebView2.Core import (
            CoreWebView2PermissionKind,
            CoreWebView2PermissionState,
        )
        from System import Action
    except Exception:
        return
    native=getattr(window,'native',None)
    browser=getattr(native,'browser',None)
    wv=getattr(browser,'webview',None)
    if native is None or wv is None:
        return

    def _attach():
        core=getattr(wv,'CoreWebView2',None)
        if core is None:
            return

        def _on_permission(_sender, args):
            try:
                uri=str(args.Uri or '')
                if args.PermissionKind==CoreWebView2PermissionKind.Microphone and uri.startswith(expected_origin):
                    args.State=CoreWebView2PermissionState.Allow
            except Exception:
                pass

        core.PermissionRequested+=_on_permission

    try:
        if native.InvokeRequired:
            native.Invoke(Action(_attach))
        else:
            _attach()
    except Exception:
        pass

def run_desktop(url: str, port: int) -> None:
    import uvicorn

    try:
        import webview
    except ImportError as exc:
        raise RuntimeError('Desktop mode requires pywebview. Run START_EDWIN.bat to install it.') from exc

    server=uvicorn.Server(uvicorn.Config(app,host=HOST,port=port,access_log=False,log_level='warning'))
    server_thread=threading.Thread(target=server.run,name='edwin-local-server',daemon=True)
    server_thread.start()
    deadline=time.monotonic()+10
    while not server.started and server_thread.is_alive() and time.monotonic()<deadline:
        time.sleep(0.05)
    if not server.started:
        server.should_exit=True
        server_thread.join(timeout=5)
        raise RuntimeError('EDWIN local server did not start within 10 seconds.')

    try:
        desktop_api=DesktopWindowApi()
        window=webview.create_window(
            'EDWIN Windows Companion',
            url,
            width=1440,
            height=900,
            min_size=(1024,720),
            js_api=_DesktopJsBridge(desktop_api),
            background_color='#000d0f',
        )
        desktop_api.window=window
        window.events.before_load+=lambda:_grant_local_mic_permission(window,f'http://127.0.0.1:{port}/')
        webview.start(gui='edgechromium')
    finally:
        server.should_exit=True
        server_thread.join(timeout=10)


if __name__=='__main__':
    import argparse
    import uvicorn

    parser=argparse.ArgumentParser(description='Run the local EDWIN Windows Companion.')
    parser.add_argument('--desktop',action='store_true',help='Open EDWIN in a standalone desktop window.')
    args=parser.parse_args()
    port=select_port()
    url=f'http://127.0.0.1:{port}/'
    print('\n'+'='*65+'\n EDWIN Windows Companion\n Open: '+url+'\n Local only | Actions require your approval\n'+'='*65+'\n',flush=True)
    if args.desktop:
        run_desktop(url,port)
    else:
        threading.Timer(1.1,lambda:webbrowser.open(url)).start()
        uvicorn.run(app,host=HOST,port=port,access_log=False,log_level='warning')
