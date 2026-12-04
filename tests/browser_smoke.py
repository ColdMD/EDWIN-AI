"""Headless UI smoke using mocked local server responses.
The CI browser environment blocks real localhost navigation, but this still
exercises the injected browser UI, button wiring, and approval flow.
"""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
from playwright.async_api import async_playwright

ROOT=Path(__file__).resolve().parents[1]

async def smoke():
    html=(ROOT/'ui'/'index.html').read_text(encoding='utf-8')
    html=html.replace('/* EDWIN_LOCAL_SESSION_TOKEN */','window.EDWIN_LOCAL_TOKEN="MOCK_TEST_TOKEN";')
    html=html.replace("location.hostname==='127.0.0.1'",'true')
    html=html.replace("const apiUrl='/agent/'", "const apiUrl='https://edwin.mock/agent/'")
    html=html.replace("await api('/system')", "await api('https://edwin.mock/system')")
    html=html.replace("fetch('/assistant/reply'", "fetch('https://edwin.mock/assistant/reply'")
    html=html.replace("fetch('/screen/analyze'", "fetch('https://edwin.mock/screen/analyze'")
    async with async_playwright() as pw:
        if sys.platform=='win32':
            browser=await pw.chromium.launch(channel='msedge',headless=True)
        else:
            browser=await pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
        page=await browser.new_page(viewport={'width':1440,'height':900})
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        captured_search=[]
        async def fulfill(route):
            url=route.request.url
            if url.endswith('/agent/plan'):
                captured_plan.update(route.request.post_data_json)
                body={'job_id':'testjob1234567890','status':'needs_approval','summary':'Open Notepad',
                      'steps':[{'tool':'open_app','args':{'app':'notepad'}}], 'answer':''}
            elif url.endswith('/agent/approve'):
                body={'status':'queued','job_id':'testjob1234567890'}
            elif '/agent/status/' in url:
                body={'status':'completed','summary':'Open Notepad',
                      'steps':[{'tool':'open_app','args':{'app':'notepad'}}],
                      'results':[{'step':1,'tool':'open_app','ok':True,'result':{'message':'Opened notepad'}}]}
            elif url.endswith('/system'):
                body={'cpu':10,'memory':34,'platform':'WINDOWS'}
            elif url.endswith('/assistant/reply'):
                captured_search.append(route.request.post_data_json)
                body={'reply':'Space news summary from live search.','query':'latest space news',
                      'sources':[{'title':'NASA News','uri':'https://www.nasa.gov/'}]}
            elif url.endswith('/screen/analyze'):
                body={'reply':'On Notepad, I see your project draft.','window':'Notepad','text':'Project draft','mode':'ocr_local'}
            else:body={}
            await route.fulfill(status=200,headers={'access-control-allow-origin':'*','Content-Type':'application/json'},body=json.dumps(body))
        await page.route('https://edwin.mock/**',fulfill)
        await page.set_content(html,wait_until='domcontentloaded')
        await page.wait_for_timeout(800)
        print('Title:',await page.title())
        captured_plan={}
        assert await page.locator('#avatar').is_visible()
        assert await page.locator('#agentMode').is_checked()
        assert not await page.locator('#agentPanel').is_visible()
        assert not await page.locator('#agentSendBtn').is_visible()
        assert await page.locator('#chatlog .message.sys p').inner_text()=='EDWIN online.'
        assert await page.locator('#chatlog .message.sys strong').inner_text()=='SYS'
        assert await page.locator('#messageCount').is_hidden()
        assert await page.locator('#commandForm .drop').is_visible()
        assert await page.locator('#commandForm .mbtn').is_visible()
        assert await page.locator('#commandForm .xbtn').is_visible()
        assert await page.locator('#commandForm #agentMode').count()==0
        assert await page.locator('#attachment').inner_text()=='No file loaded'
        for width,height in ((1440,900),(800,800),(390,850)):
            await page.set_viewport_size({'width':width,'height':height})
            communications=await page.locator('.right>.panel').nth(0).bounding_box()
            command=await page.locator('.right>.panel').nth(1).bounding_box()
            assert communications and command and communications['width']>=300
            assert communications['height']>command['height'],(width,communications,command)
        await page.set_viewport_size({'width':1440,'height':900})
        await page.screenshot(path=str(Path(tempfile.gettempdir())/'edwin_panel_layout.png'))
        await page.evaluate("""() => {
            window.__fullscreenToggles=0;
            window.pywebview={api:{toggle_fullscreen:async()=>{window.__fullscreenToggles++}}};
        }""")
        await page.locator('#fullscreenBtn').click()
        await page.wait_for_function("window.__fullscreenToggles === 1")
        assert await page.locator('#fullscreenBtn').get_attribute('aria-pressed')=='true'
        await page.locator('#controlsBtn').click()
        await page.locator('#controlFull').click()
        await page.wait_for_function("window.__fullscreenToggles === 2")
        assert await page.locator('#fullscreenBtn').get_attribute('aria-pressed')=='false'
        await page.evaluate("() => { delete window.pywebview; }")
        language_checks=await page.evaluate("""() => {
            document.querySelector('#replyLanguage').value='auto';
            document.querySelector('#micLanguage').value='en-GB';
            voiceList=[
                {voiceURI:'english',name:'English',lang:'en-GB',localService:true},
                {voiceURI:'french',name:'French',lang:'fr_FR',localService:true}
            ];
            return {
                spanish:detectLanguage('Hola, ¿cómo estás? Muchas gracias.'),
                french:detectLanguage('Bonjour, merci beaucoup.'),
                hindi:detectLanguage('नमस्ते, आप कैसे हैं?'),
                marker:detectLanguage('Bonjour','fr_FR'),
                installedVoice:chooseVoice('fr-FR')?.lang||null
            };
        }""")
        assert language_checks=={
            'spanish':'es-ES','french':'fr-FR','hindi':'hi-IN',
            'marker':'fr-FR','installedVoice':'fr_FR'
        },language_checks
        no_english_voice=await page.evaluate("""() => {
            voiceList=[{voiceURI:'english',name:'English',lang:'en-GB',localService:true}];
            const result=chooseVoice('fr-FR');
            const synth=speechSynthesis, originalSpeak=synth.speak;
            let spoken;
            synth.speak=u=>{spoken={lang:u.lang,voice:u.voice?.lang||null}};
            browserSpeak('Bonjour tout le monde.',false,'fr-FR');
            cancelSpeech();
            synth.speak=originalSpeak;
            voiceList=speechSynthesis.getVoices();
            return {voice:result,spoken};
        }""")
        assert no_english_voice=={'voice':None,'spoken':{'lang':'fr-FR','voice':None}}
        await page.locator('#command').fill('who made you?')
        await page.locator('#commandForm button[type=submit]').click()
        await page.get_by_text('I was created and developed by KS Muhammad.',exact=True).wait_for(timeout=5000)
        assert await page.locator('#chatlog .message.user strong').last.inner_text()=='YOU'
        assert await page.locator('#commandForm #micLanguage').count()==0
        await page.locator('#command').fill('what do you remember?')
        await page.locator('#commandForm button[type=submit]').click()
        await page.get_by_text('I have no saved memories yet.',exact=False).wait_for(timeout=5000)
        assert captured_plan=={}
        await page.evaluate("() => { window.__spokenReplies=[]; window.__edwinSpeak=window.speak; window.speak=text=>window.__spokenReplies.push(text); }")
        await page.evaluate("submit('what time is it?',true)")
        await page.wait_for_function("window.__spokenReplies.length === 1",timeout=5000)
        assert captured_plan=={}
        await page.evaluate("() => { window.speak=window.__edwinSpeak; delete window.__edwinSpeak; }")
        await page.evaluate("""() => {
            state.apiKey = 'STALE_TEST_KEY';
            const input = document.querySelector('#apiKey');
            input.value = 'CURRENT_TEST_KEY';
            input.dispatchEvent(new Event('input', {bubbles: true}));
        }""")
        await page.locator('#command').fill('open notepad')
        await page.locator('#commandForm button[type=submit]').click()
        await page.get_by_text('Certainly. Notepad is open.',exact=True).wait_for(timeout=12000)
        assert not await page.locator('#agentPanel').is_visible()
        assert captured_plan['gemini_key']=='CURRENT_TEST_KEY'
        await page.locator('#settingsBtn').click()
        await page.locator('#agentAutoApprove').uncheck()
        await page.locator('#command').fill('open notepad')
        await page.locator('#commandForm button[type=submit]').click()
        await page.get_by_text('This action needs your confirmation before EDWIN proceeds.',exact=True).wait_for(timeout=12000)
        await page.get_by_role('button',name='CONFIRM').click()
        await page.get_by_text('Certainly. Notepad is open.',exact=True).wait_for(timeout=12000)
        assert not await page.locator('#agentPanel').is_visible()
        await page.locator('#settingsBtn').click()
        await page.locator('#agentAutoApprove').check()
        await page.evaluate("() => { state.connected=false; window.__keylessSpoken=[]; window.__origSpeak=window.speak; window.speak=(t,f,l)=>window.__keylessSpoken.push({t,l}); }")
        previous_assistant_count=await page.locator('#chatlog .message.assistant').count()
        await page.locator('#command').fill('latest space news')
        await page.locator('#commandForm button[type=submit]').click()
        current_reply=page.locator('#chatlog .message.assistant').nth(previous_assistant_count).locator('p')
        await current_reply.get_by_text('Space news summary from live search.',exact=True).wait_for(timeout=5000)
        await page.wait_for_function("window.__keylessSpoken.length === 1",timeout=5000)
        assert await page.locator('#sourcePanel a.source-link').count()>=1
        await page.evaluate("() => { state.connected=true; state.apiKey='MOCK_GEMINI_KEY'; }")
        previous_assistant_count=await page.locator('#chatlog .message.assistant').count()
        await page.locator('#command').fill('Can you give me the latest UFC news going on?')
        await page.locator('#commandForm button[type=submit]').click()
        current_reply=page.locator('#chatlog .message.assistant').nth(previous_assistant_count).locator('p')
        await current_reply.get_by_text('Space news summary from live search.',exact=True).wait_for(timeout=5000)
        assert await page.locator('#sourcePanel a.source-link').count()>=1
        assert captured_search[-1]['text']=='Can you give me the latest UFC news going on?'
        await page.locator('#command').fill('describe my screen')
        await page.locator('#commandForm button[type=submit]').click()
        await page.get_by_text('On Notepad, I see your project draft.',exact=False).wait_for(timeout=5000)
        await page.wait_for_function("window.__keylessSpoken.length === 3",timeout=5000)
        await page.evaluate("() => { startListening=()=>{}; }")
        await page.locator('#micBtn').click()
        assert await page.locator('#micLabel').inner_text()=='MIC MUTED'
        await page.locator('#micBtn').click()
        assert await page.locator('#micLabel').inner_text()=='MIC ACTIVE'
        await page.evaluate("() => submit('open notepad',true)")
        await page.locator('#chatlog .message.assistant p').filter(
            has_text='Certainly. Notepad is open.'
        ).last.wait_for(timeout=12000)
        await page.keyboard.press('Escape')
        assert await page.locator('#chatlog .message.sys').last.locator('p').inner_text()=='Interrupted — listening…'
        await page.evaluate("() => { window.speak=window.__origSpeak; delete window.__origSpeak; }")
        await page.locator('#settingsBtn').click()
        assert await page.locator('#apiKey').is_visible()
        gemini_request=await page.evaluate("""async () => {
            let captured;
            const originalFetch = window.fetch.bind(window);
            window.fetch = async (input, init = {}) => {
                if (String(input) === '/gemini/proxy') {
                    captured = {url: String(input), headers: init.headers, body: JSON.parse(init.body)};
                    return new Response(JSON.stringify({models: []}), {
                        status: 200,
                        headers: {'content-type': 'application/json'}
                    });
                }
                return originalFetch(input, init);
            };
            await geminiFetch('models?pageSize=100', 'PROXY_TEST_KEY', {
                signal: new AbortController().signal
            });
            return captured;
        }""")
        assert gemini_request['url']=='/gemini/proxy'
        assert gemini_request['headers']['x-edwin-token']=='MOCK_TEST_TOKEN'
        assert gemini_request['body']['api_key']=='PROXY_TEST_KEY'
        assert gemini_request['body']['path']=='models?pageSize=100'
        await page.evaluate("""() => {
            window.__voiceRequests = [];
            const originalFetch = window.fetch.bind(window);
            window.fetch = async (input, init = {}) => {
                if (String(input).includes('/voice/voicestudio') || String(input).includes('localhost:3900') || String(input) === '/speech/edge') {
                    window.__voiceRequests.push({
                        url: String(input),
                        method: init.method,
                        headers: init.headers,
                        body: JSON.parse(init.body)
                    });
                    return new Response(new Uint8Array(64), {
                        status: 200,
                        headers: {'content-type': String(input) === '/speech/edge' ? 'audio/mpeg' : 'audio/wav'}
                    });
                }
                return originalFetch(input, init);
            };
            HTMLMediaElement.prototype.play = () => Promise.resolve();
        }""")
        assert await page.locator('#ttsProvider').input_value() == 'edge'
        assert await page.locator('#voiceSelect').input_value() == 'style:tonys-jarvis'
        await page.locator('#testVoice').click()
        await page.wait_for_function("window.__voiceRequests.length === 1", timeout=5000)
        edge_request = await page.evaluate("window.__voiceRequests[0]")
        assert edge_request['url'] == '/speech/edge'
        assert edge_request['body']['voice'] == 'en-GB-RyanNeural'
        await page.locator('#ttsProvider').select_option('voicestudio')
        await page.locator('#voiceStudioVoice').fill('alloy')
        await page.locator('#testVoice').click()
        await page.wait_for_function("window.__voiceRequests.length === 2", timeout=5000)
        voice_request = await page.evaluate("window.__voiceRequests[1]")
        assert voice_request['url'] == '/voice/voicestudio'
        assert voice_request['method'] == 'POST'
        assert voice_request['headers']['x-edwin-token'] == 'MOCK_TEST_TOKEN'
        assert voice_request['body']['endpoint'] == 'http://localhost:3900/v1/audio/speech'
        assert voice_request['body']['api_key'] == 'local'
        assert voice_request['body']['model'] == 'tts-1'
        assert voice_request['body']['voice'] == 'alloy'
        assert voice_request['body']['response_format'] == 'wav'
        print('JS page errors:',errors[:6])
        assert not errors,errors
        await page.screenshot(path=str(Path(tempfile.gettempdir())/'edwin_browser_smoke.png'))
        await browser.close()

if __name__=='__main__':asyncio.run(smoke())
