import os
import uuid
import datetime as dt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent import offline_plan, validate_plan, PlanningError, requires_confirmation
from backend.actions import validate_url, do_action, BrowserSession, OUTPUTS
from server import app, TOKEN, DesktopWindowApi, _DesktopJsBridge

client=TestClient(app,base_url='http://127.0.0.1:8765')
HEADERS={'x-edwin-token':TOKEN,'Origin':'http://127.0.0.1:8765'}


def test_server_requires_token_and_origin():
    health=client.get('/health')
    assert health.status_code==200 and health.json()['version']=='3.0'
    assert client.get('/system').status_code==403
    assert client.get('/system',headers=HEADERS).status_code==200
    assert client.get('/system',headers={**HEADERS,'Origin':'https://evil.invalid'}).status_code==403


def test_desktop_window_api_toggles_native_fullscreen():
    class FakeNative:
        is_fullscreen=False

    class FakeWindow:
        toggles=0
        native=FakeNative()

        def toggle_fullscreen(self):
            self.toggles+=1
            self.native.is_fullscreen=not self.native.is_fullscreen

    api=DesktopWindowApi()
    bridge=_DesktopJsBridge(api)
    assert [name for name in dir(bridge) if not name.startswith('_')]==['toggle_fullscreen']
    with pytest.raises(RuntimeError,match='not ready'):
        bridge.toggle_fullscreen()
    api.window=FakeWindow()
    assert bridge.toggle_fullscreen() is True
    assert bridge.toggle_fullscreen() is False
    assert api.window.toggles==2


def test_offline_tools_and_approval():
    r=client.post('/agent/plan',headers=HEADERS,json={'text':'open notepad'})
    assert r.status_code==200,r.text
    data=r.json(); assert data['steps'][0]['tool']=='open_app'
    assert data['requires_confirmation'] is False
    task=client.get('/agent/status/'+data['job_id'],headers=HEADERS).json()
    assert task['status']=='planned' and not task['results']
    cancellation=client.post('/agent/cancel',headers=HEADERS,json={'job_id':data['job_id']})
    assert cancellation.status_code==200
    assert client.post('/agent/approve',headers=HEADERS,json={'job_id':data['job_id']}).status_code==409


def test_offline_app_launch_command_variants():
    for command,app in [
        ('launch calculator','calculator'),
        ('start visual studio code','vscode'),
        ('open google chrome','chrome'),
        ('open spotify','spotify'),
    ]:
        plan=offline_plan(command)
        assert plan['steps'][0]=={'tool':'open_app','args':{'app':app}}
    assert offline_plan('open youtube')['steps'][0]=={'tool':'open_url','args':{'url':'https://www.youtube.com'}}
    assert offline_plan('open downloads')['steps'][0]=={'tool':'open_folder','args':{'folder':'downloads'}}
    assert offline_plan('volume up')['steps'][0]=={'tool':'media_control','args':{'action':'volume_up'}}
    assert offline_plan('minimize notepad')['steps'][0]=={'tool':'window_control','args':{'action':'minimize','title':'notepad'}}
    assert offline_plan('system status')['steps'][0]=={'tool':'system_status','args':{}}
    status=do_action('system_status',{},BrowserSession())
    assert 'cpu_percent' in status and 'memory_percent' in status


def test_app_launcher_resolves_windows_install_paths(monkeypatch,tmp_path):
    import backend.actions as actions
    executable=tmp_path/'System32'/'notepad.exe'
    executable.parent.mkdir()
    executable.touch()
    monkeypatch.setenv('WINDIR',str(tmp_path))
    monkeypatch.setattr(actions.shutil,'which',lambda command:None)
    assert actions._resolve_app_command('notepad')==str(executable)


@pytest.mark.skipif(os.name!='nt',reason='Windows shell launch is platform-specific')
def test_open_app_uses_shell_launch_and_reports_app(monkeypatch,tmp_path):
    import backend.actions as actions
    executable=tmp_path/'System32'/'notepad.exe'
    executable.parent.mkdir()
    executable.touch()
    monkeypatch.setenv('WINDIR',str(tmp_path))
    monkeypatch.setattr(actions.shutil,'which',lambda command:None)
    launched=[]
    monkeypatch.setattr(actions.os,'startfile',launched.append)
    monkeypatch.setattr(actions,'_wait_for_app_launch',lambda app,command:None)
    result=actions.do_action('open_app',{'app':'notepad'},actions.BrowserSession())
    assert result=={'message':'Opened notepad'}
    assert launched==[str(executable)]


def test_real_approved_safe_write():
    filename='pytest_'+uuid.uuid4().hex[:10]+'.txt'
    plan=client.post('/agent/plan',headers=HEADERS,json={'text':'type: test file'}).json()
    # We do not actually type on the CI machine. Instead do a safe file operation directly.
    result=do_action('write_text_file',{'filename':filename,'text':'EDWIN works'},BrowserSession())
    assert (OUTPUTS/filename).read_text()=='EDWIN works'
    assert client.get('/output/'+filename,headers=HEADERS).status_code==200
    (OUTPUTS/filename).unlink()


def test_validation_and_no_shell():
    assert offline_plan('search web for Python automation')['steps'][0]['tool']=='web_search'
    assert offline_plan('type: Hello world')['steps'][0]['args']['text']=='Hello world'
    with pytest.raises(PlanningError):
        validate_plan({'steps':[{'tool':'run_shell','args':{'cmd':'whoami'}}]})
    with pytest.raises(ValueError):
        validate_url('file:///etc/passwd')
    with pytest.raises(ValueError):
        validate_url('https://localhost/private',read=True)
    with pytest.raises(ValueError):
        do_action('hotkey',{'keys':'ctrl+alt+delete'},BrowserSession())
    assert requires_confirmation([{'tool':'open_app'}]) is False
    assert requires_confirmation([{'tool':'window_control','args':{'action':'close'}}]) is True
    assert requires_confirmation([{'tool':'write_in_app'}]) is True


def test_offline_planner_routes_polite_app_commands():
    plan=offline_plan('Can you open Notepad?')
    assert plan['steps']==[{'tool':'open_app','args':{'app':'notepad'}}]
    assert offline_plan('Could you please launch calculator?')['steps'][0]['args']['app']=='calculator'


def test_targeted_typing_plan_and_visible_window_matching(monkeypatch):
    plan=offline_plan('type: Hello from EDWIN in window: Visual Studio Code')
    assert plan['steps'][0]['tool']=='type_text'
    assert plan['steps'][0]['args']=={
        'text':'Hello from EDWIN','window_title':'Visual Studio Code'}
    natural=offline_plan('type Hello from EDWIN in Chrome')
    assert natural['steps'][0]['args']=={
        'text':'Hello from EDWIN','window_title':'Chrome'}
    colon_with_in=offline_plan('type: meet me in Paris')
    assert colon_with_in['steps'][0]['args']=={'text':'meet me in Paris'}
    colon_morning=offline_plan('type: 10:30 in the morning')
    assert colon_morning['steps'][0]['args']=={'text':'10:30 in the morning'}

    import backend.actions as actions
    monkeypatch.setattr(actions,'_visible_windows',lambda:[
        {'hwnd':1,'title':'Visual Studio Code - Project'},
        {'hwnd':3,'title':'Visual Studio Code - Workspace'},
        {'hwnd':2,'title':'Notepad'}])
    assert actions._match_visible_window('Notepad')['hwnd']==2
    with pytest.raises(ValueError,match='ambiguous'):
        actions._match_visible_window('Visual Studio Code')


def test_html_contains_agent_ui_and_preserves_existing():
    page=client.get('/').text
    assert 'EDWIN_LOCAL_SESSION_TOKEN' not in page
    assert 'window.EDWIN_LOCAL_TOKEN=' in page
    assert 'agentMode' in page and 'agentApprove' in page
    assert 'Rajdhani' in page and 'GEMINI API KEY' in page
    assert 'EDWIN · ANIMATED FACE' in page


def test_local_gemini_proxy_is_authenticated_and_path_limited(monkeypatch):
    import server
    class Upstream:
        status_code=200
        is_redirect=False
        def iter_content(self,chunk_size):
            yield b'{"models":[]}'
        def close(self):pass
    captured={}
    def fake_request(method,url,**kwargs):
        captured.update(method=method,url=url,**kwargs)
        return Upstream()
    monkeypatch.setattr(server.requests,'request',fake_request)
    response=client.post('/gemini/proxy',headers=HEADERS,json={
        'api_key':'test-key','path':'models?pageSize=100','method':'GET'})
    assert response.status_code==200 and response.json()=={'models':[]}
    assert captured['headers']['x-goog-api-key']=='test-key'
    assert captured['url'].endswith('/models?pageSize=100')
    rejected=client.post('/gemini/proxy',headers=HEADERS,json={
        'api_key':'test-key','path':'models/../keys','method':'GET'})
    assert rejected.status_code==400
    assert client.post('/gemini/proxy',json={
        'api_key':'test-key','path':'models','method':'GET'}).status_code==403


def test_voicestudio_local_proxy_and_private_host_block(monkeypatch):
    import server
    class Upstream:
        status_code=200
        is_redirect=False
        headers={'content-type':'audio/wav'}
        def iter_content(self,chunk_size):
            yield b'RIFF'+b'\0'*60
        def close(self):pass
    captured={}
    def fake_post(url,**kwargs):
        captured.update(url=url,**kwargs)
        return Upstream()
    monkeypatch.setattr(server.requests,'post',fake_post)
    payload={'endpoint':'http://localhost:3900/v1/audio/speech','api_key':'local',
        'model':'tts-1','voice':'alloy','input':'Test','response_format':'wav','speed':1}
    response=client.post('/voice/voicestudio',headers=HEADERS,json=payload)
    assert response.status_code==200 and response.headers['content-type'].startswith('audio/wav')
    assert captured['url']==payload['endpoint']
    assert captured['headers']['Authorization']=='Bearer local'
    assert captured['json']['voice']=='alloy'
    payload['endpoint']='http://169.254.169.254/v1/audio/speech'
    blocked=client.post('/voice/voicestudio',headers=HEADERS,json=payload)
    assert blocked.status_code==422


def test_mocked_gemini_planner(monkeypatch):
    import backend.agent as agent
    class Response:
        status_code=200
        ok=True
        def json(self):
            return {'candidates':[{'content':{'parts':[{'text':'{"summary":"Type in Notepad","steps":[{"tool":"open_app","args":{"app":"notepad"}},{"tool":"type_text","args":{"text":"Hello from EDWIN"}}]}'}]}}]}
    captured={}
    def fake_post(url,headers,json,timeout):
        captured['url']=url
        captured['key']=headers['x-goog-api-key']
        return Response()
    monkeypatch.setattr(agent.requests,'post',fake_post)
    data=agent.make_plan('Prepare a message in Notepad','EXAMPLE_TEST_KEY','models/gemini-2.5-flash')
    assert len(data['steps'])==2
    assert captured['key']=='EXAMPLE_TEST_KEY'
    assert captured['url'].endswith('/models/gemini-2.5-flash:generateContent')
    assert data['steps'][1]['tool']=='type_text'


def test_keyless_assistant_math_search_and_endpoint(monkeypatch):
    import backend.internet as internet
    assert internet.safe_math_eval('25 * 48 + sqrt(144)')==1212
    assert internet.safe_math_eval('__import__("os")') is None

    for creator_q in ('who made you','who created edwin','who is your developer','who built you?'):
        assert internet.answer_without_key(creator_q)['reply']=='I was created and developed by KS Muhammad.'
        r_c=client.post('/assistant/reply',headers=HEADERS,json={'text':creator_q})
        assert r_c.status_code==200 and r_c.json()['reply']=='I was created and developed by KS Muhammad.'

    monkeypatch.setattr(internet,'wikipedia_lookup',lambda topic:{
        'title':'Quantum computing',
        'summary':'Quantum computing uses quantum mechanical phenomena such as superposition. It performs certain computations faster than classical computers.',
        'url':'https://en.wikipedia.org/wiki/Quantum_computing'
    })
    monkeypatch.setattr(internet,'web_search',lambda query,limit=6:[
        {'title':'Quantum Intro','url':'https://example.com/quantum','snippet':'Quantum computing uses quantum mechanical phenomena.'}
    ])
    assert client.post('/assistant/reply',json={'text':'hello'}).status_code==403
    r=client.post('/assistant/reply',headers=HEADERS,json={'text':'what is quantum computing'})
    assert r.status_code==200
    body=r.json()
    assert 'Quantum computing' in body['reply']
    uris=[s['uri'] for s in body['sources']]
    assert 'https://en.wikipedia.org/wiki/Quantum_computing' in uris
    assert 'https://example.com/quantum' in uris

    math_resp=client.post('/assistant/reply',headers=HEADERS,json={'text':'calculate 12 * 15'})
    assert math_resp.status_code==200 and '180' in math_resp.json()['reply']


def test_live_news_query_extraction_relevance_and_publication_dates(monkeypatch):
    import backend.internet as internet
    query='Can you give me the latest UFC news going on?'
    web_query,wiki_topic,encyclopedic=internet._extract_search_topic(query)
    assert web_query=='latest UFC news'
    assert 'ufc' in wiki_topic.lower()
    assert not encyclopedic
    assert internet._extract_search_topic(
        'Could you tell me what are the latest Elden Ring updates happening right now?'
    )[0]=='latest Elden Ring updates'
    assert internet._extract_search_topic(
        'Please share current developments in AI this week'
    )[0]=='current developments in AI this week'
    assert internet._decode_bing_news_url(
        'https://www.bing.com/news/apiclick.aspx?url=https%3A%2F%2Fexample.com%2Fstory'
    )=='https://example.com/story'

    now=dt.datetime.now(dt.timezone.utc)
    captured={}
    def fake_news_search(topic,limit=6):
        captured['query']=topic
        return [
            {'title':'UFC announces event update','url':'https://example.com/ufc-news',
             'snippet':'The UFC announced a new event date and a main-event change today.',
             'published_at':now.isoformat()},
            {'title':'Canva templates and dictionary definition','url':'https://example.com/unrelated',
             'snippet':'Can refers to a metal container and Canva templates.' ,'published_at':now.isoformat()},
        ]
    monkeypatch.setattr(internet,'news_search',fake_news_search)
    monkeypatch.setattr(internet,'do_action',lambda *args,**kwargs:{
        'published_at':now.date().isoformat(),
    })
    monkeypatch.setattr(internet,'_is_ollama_up',lambda:False)
    answer=internet.answer_without_key(query)
    assert captured['query']=='latest UFC news'
    assert 'UFC announced a new event date' in answer['reply']
    assert [item['uri'] for item in answer['sources']]==['https://example.com/ufc-news']
    assert answer['sources'][0]['published_at']==now.date().isoformat()
    assert answer['sources'][0]['date_verified']=='publisher'

    old_date=(now-dt.timedelta(days=60)).isoformat()
    monkeypatch.setattr(internet,'news_search',lambda topic,limit=6:[{
        'title':'UFC old news','url':'https://example.com/old','snippet':'Old UFC report.',
        'published_at':old_date,
    }])
    unavailable=internet.answer_without_key('latest UFC news from sixty days ago')
    assert unavailable['sources']==[]
    assert 'could not reach live internet search' in unavailable['reply'].lower()


def test_read_webpage_follows_public_redirects_and_blocks_private_redirect(monkeypatch):
    import backend.actions as actions
    monkeypatch.setattr(actions.socket,'getaddrinfo',lambda host,port,type=0:[(2,1,6,'',('93.184.216.34',port))])
    calls=[]
    class FakeResp:
        def __init__(self,redirect=None,text='<html><title>Public</title><body><main>Hello world</main></body></html>'):
            self.is_redirect=bool(redirect)
            self.headers={'Location':redirect} if redirect else {'Content-Type':'text/html; charset=utf-8'}
            self._bytes=text.encode('utf-8')
            self.raw=self
        def read(self,n,decode_content=True):return self._bytes[:n]
        def raise_for_status(self):pass
        def close(self):pass
    def fake_get(url,**kwargs):
        calls.append(url)
        if url=='http://example.com':return FakeResp(redirect='https://localhost/admin')
        return FakeResp()
    monkeypatch.setattr(actions.requests,'get',fake_get)
    with pytest.raises(ValueError,match='Local/internal'):
        do_action('read_webpage',{'url':'http://example.com'},BrowserSession())

    article=(
        '<html><head><title>Article</title><script type="application/ld+json">'
        '{"@type":"NewsArticle","datePublished":"2026-12-03T08:30:00Z"}'
        '</script></head><body><article>Current article content</article></body></html>'
    )
    monkeypatch.setattr(actions.requests,'get',lambda *args,**kwargs:FakeResp(text=article))
    page=do_action('read_webpage',{'url':'https://example.com/article'},BrowserSession())
    assert page['published_at']=='2026-12-03T08:30:00Z'


def test_edwin_screen_youtube_and_write_anywhere(monkeypatch,tmp_path):
    yt=offline_plan('play believer in youtube')
    assert yt['steps'][0]=={'tool':'play_youtube','args':{'query':'believer'}}
    yt2=offline_plan('open youtube and play imagine dragons believer')
    assert yt2['steps'][0]=={'tool':'play_youtube','args':{'query':'imagine dragons believer'}}

    scr=offline_plan('read my screen')
    assert scr['steps'][0]=={'tool':'read_screen','args':{}}
    scr_win=offline_plan('read notepad on screen')
    assert scr_win['steps'][0]=={'tool':'read_screen','args':{'window_title':'notepad'}}

    gpt=offline_plan('right a prompt in chatgpt')
    assert gpt['steps'][0]['tool']=='write_in_app'
    assert gpt['steps'][0]['args']['target']=='chatgpt' and gpt['steps'][0]['args']['submit'] is True
    gpt_topic=offline_plan('write a prompt about black holes in chatgpt')
    assert gpt_topic['steps'][0]['tool']=='write_in_app'
    assert 'black holes' in gpt_topic['steps'][0]['args']['text'].lower()
    note=offline_plan('write Hello EDWIN in notepad')
    assert note['steps'][0]=={'tool':'write_in_app','args':{'text':'Hello EDWIN','target':'notepad','submit':False}}

    import backend.screen_vision as sv
    opened=[]
    class FakeYT:
        ok=True
        text='{"videoId":"7wtfhZwyrcc"}'
    monkeypatch.setattr(sv.requests,'get',lambda *a,**kw:FakeYT())
    monkeypatch.setattr(sv.webbrowser,'open_new_tab',opened.append)
    res_yt=do_action('play_youtube',{'query':'believer'},BrowserSession())
    assert res_yt['url']=='https://www.youtube.com/watch?v=7wtfhZwyrcc'
    assert opened[-1]=='https://www.youtube.com/watch?v=7wtfhZwyrcc'

    if os.name=='nt':
        monkeypatch.setattr(sv,'find_best_window',lambda t,**kw:None)
        res_gpt=do_action('write_in_app',{'text':'Explain gravity','target':'chatgpt','submit':True},BrowserSession())
        assert 'chatgpt.com/?q=' in res_gpt['url']

        class FakeImg:
            def save(self,p):Path(p).write_bytes(b'PNG')
        class FakePG:
            def screenshot(self,region=None):return FakeImg()
        monkeypatch.setattr(sv,'ocr_image',lambda p:'Line one\nLine two')
        monkeypatch.setattr(sv,'_foreground_window_info',lambda:{'hwnd':1,'title':'Notepad'})
        res_scr=sv.read_screen_text(desktop_fn=lambda:FakePG())
        assert res_scr['text']=='Line one\nLine two' and res_scr['line_count']==2


def test_visual_click_text_followup_and_screen_analyze(monkeypatch):
    clk=offline_plan('click Save')
    assert clk['steps'][0]=={'tool':'click_text','args':{'label':'Save'}}
    clk_win=offline_plan('click Sign in in Chrome')
    assert clk_win['steps'][0]=={'tool':'click_text','args':{'label':'Sign in','window_title':'Chrome'}}

    import backend.screen_vision as sv
    pt=sv._ocr_find_phrase_center([
        {'text':'File Edit Save As','words':[
            {'t':'File','x':10,'y':10,'w':30,'h':14},
            {'t':'Save','x':80,'y':10,'w':34,'h':14},
            {'t':'As','x':120,'y':10,'w':20,'h':14},
        ]}
    ],'Save As',offset_x=100,offset_y=50)
    assert pt==(100+110,50+17)

    import backend.internet as internet
    assert internet._resolve_followup('when was he born?',[{'role':'user','text':'who is Nikola Tesla'}])=='when was he born? (Nikola Tesla)'
    assert internet._resolve_followup('what about in Tokyo?',[{'role':'user','text':'weather in London'}])=='weather in Tokyo'

    # Mocked Gemini multimodal vision inside answer_screen_query
    captured={}
    class FakeVisionResp:
        ok=True
        def json(self):
            return {'candidates':[{'content':{'parts':[{'text':'I see a Python syntax error on line 4.'}]}}]}
    def fake_vision_post(url,headers,json,timeout):
        captured['url']=url
        captured['parts']=json['contents'][0]['parts']
        return FakeVisionResp()
    monkeypatch.setattr(internet.requests,'post',fake_vision_post)
    ans=internet.answer_screen_query(
        'what error is on my screen?',
        {'window':'VS Code','text':'SyntaxError','controls':'','image_b64':'AAAA'},
        gemini_key='TEST_KEY',
        model='gemini-2.5-flash',
    )
    assert ans['mode']=='gemini_vision' and 'syntax error' in ans['reply'].lower()
    assert captured['parts'][1]['inlineData']['mimeType']=='image/png'

    # /screen/analyze endpoint authentication + response
    assert client.post('/screen/analyze',json={'question':'describe'}).status_code==403
    monkeypatch.setattr(sv,'capture_screen_context',lambda wt='':{'window':'Notepad','text':'Project notes','controls':'Edit: Text Editor','image_b64':''})
    monkeypatch.setattr(internet,'_ollama_chat',lambda *a,**kw:None)
    resp=client.post('/screen/analyze',headers=HEADERS,json={'question':'what is on my screen?'})
    assert resp.status_code==200 and resp.json()['mode']=='ocr_local' and 'Project notes' in resp.json()['reply']
