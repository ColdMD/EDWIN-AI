"""Gemini action-planning layer. Model output is untrusted until schema-validated.
Every plan is shown to the human before ANY Windows or browser action happens.
"""
from __future__ import annotations
import json
import re
from typing import Any
import requests
from .actions import TOOLS

GEMINI = 'https://generativelanguage.googleapis.com/v1beta'

class PlanningError(Exception):
    pass


def _failure(resp: requests.Response) -> str:
    try:
        payload = resp.json()
        msg = payload.get('error',{}).get('message','')
    except Exception:
        msg = resp.text[:260]
    common = {
        400:'The selected Gemini model rejected the request.',
        401:'Gemini rejected the API key.',
        403:'The Gemini key is not authorized for this model/project.',
        404:'Gemini model not available. Reconnect and choose another model.',
        429:'Gemini quota or rate limit has been reached.',
        500:'Gemini service error.',503:'Gemini temporarily unavailable.',
    }
    return (common.get(resp.status_code, f'Gemini HTTP {resp.status_code}.')+' '+str(msg)[:220]).strip()


def _best_model(key: str) -> str:
    try:
        r=requests.get(GEMINI+'/models',headers={'x-goog-api-key':key},timeout=15,params={'pageSize':1000})
        if not r.ok: raise PlanningError(_failure(r))
        models=[m.get('name','') for m in r.json().get('models',[]) if 'generateContent' in m.get('supportedGenerationMethods',[]) and re.match(r'^models/gemini-[A-Za-z0-9._-]+$',m.get('name','')) and not re.search('image|audio|tts|live|embedding|veo|imagen',m['name'],re.I)]
        models.sort(key=lambda s:(not bool(re.search('flash',s,re.I)), bool(re.search('preview|exp',s,re.I)), len(s)))
        if not models:raise PlanningError('Gemini provided no text-generation models.')
        return models[0].replace('models/','')
    except requests.RequestException as exc:
        raise PlanningError('Could not reach Google Gemini: '+str(exc)[:180]) from exc


def _call_gemini(key: str, model: str, prompt: str) -> dict[str, Any]:
    if not key:
        raise PlanningError('Connect Gemini in Setup first, or use an offline shortcut such as “open notepad”.')
    if not re.fullmatch(r'(?:models/)?gemini-[A-Za-z0-9._-]+',model or ''):
        model=_best_model(key)
    if model.startswith('models/'):
        model=model[7:]
    body={
        'systemInstruction':{'parts':[{'text':SYSTEM_PROMPT}]},
        'contents':[{'role':'user','parts':[{'text':prompt}]}],
        'generationConfig':{'temperature':0.1,'maxOutputTokens':2000,'responseMimeType':'application/json'},
    }
    try:
        r=requests.post(f'{GEMINI}/models/{model}:generateContent',headers={'x-goog-api-key':key,'Content-Type':'application/json'},json=body,timeout=55)
        if r.status_code==400:
            # Some older models do not accept JSON output mode; retry with ordinary text.
            body['generationConfig'].pop('responseMimeType',None)
            r=requests.post(f'{GEMINI}/models/{model}:generateContent',headers={'x-goog-api-key':key,'Content-Type':'application/json'},json=body,timeout=55)
        if not r.ok:raise PlanningError(_failure(r))
        parts=r.json().get('candidates',[{}])[0].get('content',{}).get('parts',[])
        value=''.join(p.get('text','') for p in parts if isinstance(p.get('text'),str)).strip()
        if value.startswith('```'):
            value=re.sub(r'^```(?:json)?\s*|\s*```$', '', value)
        return json.loads(value)
    except requests.RequestException as exc:
        raise PlanningError('Could not reach Gemini: '+str(exc)[:200]) from exc
    except (ValueError,KeyError,IndexError) as exc:
        raise PlanningError('Gemini did not return a readable action plan. Try a more specific command.') from exc


SYSTEM_PROMPT = '''You plan human-approved actions for EDWIN, a local Windows desktop assistant.
You have access ONLY to the described tools, never to a shell, command interpreter,
arbitrary Python/JavaScript execution or unrestricted machine access.
Return one JSON object: {"summary":"brief description","steps":[{"tool":"tool_name","args":{"...":"..."}}],"answer":"only when no actions are needed"}.
If the user asks a normal question and no desktop action is needed, return steps=[] and a brief answer.
For computer tasks, propose 1 to 10 concrete actions using these exact tools:
'''+ '\n'.join(f'{k}: {v}' for k,v in TOOLS.items()) + '''
Never invent steps, windows, coordinates, websites, filenames or selectors you do not know. If the request requires
observing a website or screen first, propose an inspection action only and explain that a follow-up command is needed.
Do not propose payments, password extraction, destructive actions, bypasses or covert monitoring.
Do not act as if tools already ran. These steps require approval in EDWIN before execution.
For typing into an already-open window use type_text. To write/type into any app or site (including launching Notepad/Word or writing a prompt in ChatGPT), use write_in_app.
To read what is currently visible on the user's screen or in a window, use read_screen.
To click any visible button, link, or text label on screen, use click_text.
To play a song or video on YouTube, use play_youtube.
To search the internet use web_search_read (for answers) or web_search (to open browser); to browse interactively use browser_open then browser_read.
Return valid JSON only; no Markdown.''' 


def offline_plan(instruction: str) -> dict[str, Any] | None:
    """Deterministic Windows & internet shortcuts that work without an LLM key."""
    q=instruction.strip()
    q=re.sub(
        r'^(?:(?:can|could|would) you (?:please )?(?=(?:open|launch|start|run|close|minimize|maximize|restore|focus|click|play|pause|mute|unmute|type|write|read|look|scan|inspect|summarize|search|google|visit|go to|take|check|show|increase|decrease|turn|volume|list|archive|ask)\b)|please\s+)',
        '',
        q,
        flags=re.I,
    ).strip()
    low=q.lower()
    websites={
        'youtube':'https://www.youtube.com','google':'https://www.google.com',
        'github':'https://github.com','gmail':'https://mail.google.com',
        'wikipedia':'https://www.wikipedia.org','chatgpt':'https://chatgpt.com',
        'reddit':'https://www.reddit.com','netflix':'https://www.netflix.com',
    }
    app_aliases={
        'calc':'calculator','file explorer':'explorer','vs code':'vscode',
        'visual studio code':'vscode','google chrome':'chrome',
        'microsoft edge':'edge','taskmgr':'task manager',
    }
    folders={'desktop','downloads','documents','pictures','music','videos'}
    m_yt=re.fullmatch(r'(?:please\s+)?(?:play\s+(.+?)\s+(?:in|on)\s+youtube|youtube\s+play\s+(.+?)|open\s+youtube\s+and\s+play\s+(.+?))[.!]?',q,re.I)
    if m_yt:
        yt_q=(m_yt.group(1) or m_yt.group(2) or m_yt.group(3) or '').strip()
        if yt_q:
            return {'summary':f'Play "{yt_q}" on YouTube','steps':[{'tool':'play_youtube','args':{'query':yt_q}}]}
    m=re.fullmatch(r'(?:please\s+)?(?:open|launch|start|run)\s+(.+?)[.!]?',low)
    if m:
        target=m.group(1).rstrip(' .!?')
        if target in websites:
            return {'summary':'Open '+target,'steps':[{'tool':'open_url','args':{'url':websites[target]}}]}
        if target in folders:
            return {'summary':'Open '+target+' folder','steps':[{'tool':'open_folder','args':{'folder':target}}]}
        target=app_aliases.get(target,target)
        if len(target)<=60 and not re.search(r'[&|;<>`$"\\]',target):
            return {'summary':'Open '+target,'steps':[{'tool':'open_app','args':{'app':target}}]}
    m_win=re.fullmatch(r'(?:please\s+)?(minimize|maximize|restore|close|focus)\s+(?:the\s+)?(?:window\s+)?(.+?)[.!]?',q,re.I)
    if m_win:
        return {'summary':f'{m_win.group(1).title()} {m_win.group(2).strip()}','steps':[{'tool':'window_control','args':{'action':m_win.group(1).lower(),'title':m_win.group(2).strip()}}]}
    m_scr=re.fullmatch(r'(?:please\s+)?(?:(?:read|look at|scan|inspect|summarize)\s+(?:my\s+|the\s+)?screen(?:\s+(?:of|in|for)\s+(.+?))?|what(?:\'s|s| is| does)\s+(?:on\s+)?(?:my\s+|the\s+)?screen(?:\s+say)?)[?.!]*',q,re.I)
    if m_scr:
        win_arg=(m_scr.group(1) or '').strip()
        return {'summary':'Read visible text from the screen','steps':[{'tool':'read_screen','args':{'window_title':win_arg} if win_arg else {}}]}
    m_scr2=re.fullmatch(r'(?:please\s+)?read\s+(.+?)\s+(?:on|from)\s+(?:my\s+|the\s+)?screen[?.!]*',q,re.I)
    if m_scr2:
        return {'summary':f'Read {m_scr2.group(1).strip()} on screen','steps':[{'tool':'read_screen','args':{'window_title':m_scr2.group(1).strip()}}]}
    m_clk_win=re.fullmatch(r'(?:please\s+)?click(?:\s+on)?\s+(?:the\s+)?(?:button\s+|link\s+|tab\s+)?(.+)\s+(?:in|on)\s+(?:the\s+)?(?:window\s+)?(.+?)[.!]?',q,re.I)
    if m_clk_win and not re.fullmatch(r'\d+\s*[, ]\s*\d+',m_clk_win.group(1).strip()):
        lbl=m_clk_win.group(1).strip().strip('"\'')
        win_t=m_clk_win.group(2).strip()
        return {'summary':f'Click "{lbl}" in {win_t}','steps':[{'tool':'click_text','args':{'label':lbl,'window_title':win_t}}]}
    m_clk=re.fullmatch(r'(?:please\s+)?click(?:\s+on)?\s+(?:the\s+)?(?:button\s+|link\s+|tab\s+)?(.+?)[.!]?',q,re.I)
    if m_clk and not re.fullmatch(r'\d+\s*[, ]\s*\d+',m_clk.group(1).strip()):
        lbl=m_clk.group(1).strip().strip('"\'')
        return {'summary':f'Click "{lbl}" on screen','steps':[{'tool':'click_text','args':{'label':lbl}}]}
    m_ask_gpt=re.fullmatch(r'(?:please\s+)?ask\s+chatgpt\s+(?:to\s+|about\s+)?(.+)',q,re.I|re.S)
    if m_ask_gpt:
        prompt_txt=m_ask_gpt.group(1).strip()
        return {'summary':'Send prompt to ChatGPT','steps':[{'tool':'write_in_app','args':{'text':prompt_txt,'target':'chatgpt','submit':True}}]}
    m_prompt_gpt=re.fullmatch(r'(?:please\s+)?(?:write|right|type|enter|draft)\s+(?:a\s+)?prompt(?:\s+(?:about|on|for)\s+(.+?))?\s+(?:in|into|on|to)\s+chatgpt(?:\s*[:\-]\s*(.+))?[.!]?',q,re.I|re.S)
    if m_prompt_gpt:
        topic=(m_prompt_gpt.group(1) or '').strip()
        explicit=(m_prompt_gpt.group(2) or '').strip()
        prompt_txt=explicit or (f'Explain {topic} clearly with practical examples and key takeaways.' if topic else 'Help me brainstorm practical ideas and next steps for my current task.')
        return {'summary':'Write prompt in ChatGPT','steps':[{'tool':'write_in_app','args':{'text':prompt_txt,'target':'chatgpt','submit':True}}]}
    m_gpt_after=re.fullmatch(r'(?:please\s+)?(?:write|right|type|enter|draft)\s+(?:a\s+)?prompt\s+(?:in|into|on|to)\s+chatgpt\s+(?:about|on|for)\s+(.+)[.!]?',q,re.I|re.S)
    if m_gpt_after:
        topic=m_gpt_after.group(1).strip()
        prompt_txt=f'Explain {topic} clearly with practical examples and key takeaways.'
        return {'summary':'Write prompt in ChatGPT','steps':[{'tool':'write_in_app','args':{'text':prompt_txt,'target':'chatgpt','submit':True}}]}
    m_write_here=re.fullmatch(r'(?:please\s+)?(?:write|right)\s*:\s*(.+)',q,re.I|re.S)
    if m_write_here:
        return {'summary':'Write into active window','steps':[{'tool':'write_in_app','args':{'text':m_write_here.group(1).strip(),'target':''}}]}
    m_write_app=re.fullmatch(r'(?:please\s+)?(?:write|right|draft|compose)\s+(?!:)(.+?)\s+(?:in|into|on)\s+(?:the\s+)?(?:window|app)?\s*[:=]?\s*(.+)',q,re.I|re.S)
    if m_write_app:
        w_text=m_write_app.group(1).strip()
        w_target=m_write_app.group(2).strip()
        submit_flag=w_target.lower() in ('chatgpt','chat gpt','gpt')
        return {'summary':f'Write into {w_target}','steps':[{'tool':'write_in_app','args':{'text':w_text,'target':w_target,'submit':submit_flag}}]}
    if re.fullmatch(r'(?:please\s+)?(?:volume up|increase volume|turn up(?: the)? volume|louder)[.!]?',low):
        return {'summary':'Increase volume','steps':[{'tool':'media_control','args':{'action':'volume_up'}}]}
    if re.fullmatch(r'(?:please\s+)?(?:volume down|decrease volume|turn down(?: the)? volume|quieter)[.!]?',low):
        return {'summary':'Decrease volume','steps':[{'tool':'media_control','args':{'action':'volume_down'}}]}
    if re.fullmatch(r'(?:please\s+)?(?:mute(?: the)? volume|mute audio|unmute volume)[.!]?',low):
        return {'summary':'Toggle volume mute','steps':[{'tool':'media_control','args':{'action':'mute'}}]}
    if re.fullmatch(r'(?:please\s+)?(?:play|pause|play pause|pause music|play music|resume music)[.!]?',low):
        return {'summary':'Play/pause media','steps':[{'tool':'media_control','args':{'action':'play_pause'}}]}
    if re.fullmatch(r'(?:please\s+)?(?:next track|next song|skip song)[.!]?',low):
        return {'summary':'Next media track','steps':[{'tool':'media_control','args':{'action':'next'}}]}
    if re.fullmatch(r'(?:please\s+)?(?:previous track|previous song)[.!]?',low):
        return {'summary':'Previous media track','steps':[{'tool':'media_control','args':{'action':'prev'}}]}
    if re.fullmatch(r'(?:check |show |what is my )?(?:system status|battery|cpu usage|ram usage|disk space)[.?]?',low):
        return {'summary':'Check Windows system status','steps':[{'tool':'system_status','args':{}}]}
    m=re.fullmatch(r'(?:please\s+)?(?:search (?:the )?web for|google|search for)\s+(.+)',q,re.I)
    if m:
        return {'summary':'Search the internet','steps':[{'tool':'web_search','args':{'query':m.group(1)}}]}
    m=re.fullmatch(r'(?:please\s+)?(?:open|visit|go to)\s+(https?://\S+)',q,re.I)
    if m:
        return {'summary':'Open webpage','steps':[{'tool':'open_url','args':{'url':m.group(1)}}]}
    m=re.fullmatch(r'(?:please\s+)?(?:read|fetch|summarize)\s+(https?://\S+)',q,re.I)
    if m:
        return {'summary':'Read public webpage','steps':[{'tool':'read_webpage','args':{'url':m.group(1)}}]}
    m_target=re.fullmatch(r'(?:please\s+)?(?:type|paste)\s*:\s*(.+?)\s+(?:in|into)\s+(?:window|app)\s*:\s*(.+)',q,re.I|re.S)
    if m_target:
        return {'summary':'Type into the requested visible window','steps':[{'tool':'type_text','args':{'text':m_target.group(1).strip(),'window_title':m_target.group(2).strip()}}]}
    m=re.fullmatch(r'(?:please\s+)?(?:type|paste)\s*:\s*(.+)',q,re.I|re.S)
    if m:
        return {'summary':'Type into the currently active window','steps':[{'tool':'type_text','args':{'text':m.group(1)}}]}
    m_target=re.fullmatch(r'(?:please\s+)?(?:type|paste)\s+(?!:)(.+?)\s+(?:in|into)\s+(?:the\s+)?(?:window|app)\s*[:=]?\s*(.+)',q,re.I|re.S)
    if m_target:
        return {'summary':'Type into the requested visible window','steps':[{'tool':'type_text','args':{'text':m_target.group(1).strip(),'window_title':m_target.group(2).strip()}}]}
    m_target=re.fullmatch(r'(?:please\s+)?(?:type|paste)\s+(?!:)(.+?)\s+(?:in|into)\s+(?:the\s+)?(.+)',q,re.I|re.S)
    if m_target:
        return {'summary':'Type into the requested visible window','steps':[{'tool':'type_text','args':{'text':m_target.group(1).strip(),'window_title':m_target.group(2).strip()}}]}
    if re.fullmatch(r'(?:take a )?screenshot(?: of (?:my|the) screen)?[.!]?',low):
        return {'summary':'Capture a desktop screenshot','steps':[{'tool':'screenshot','args':{}}]}
    m=re.fullmatch(r'(?:please\s+)?search (?:my |local )?memory for\s+(.+)',q,re.I)
    if m:
        return {'summary':'Search saved local EDWIN memories','steps':[{'tool':'search_memory','args':{'query':m.group(1)}}]}
    m=re.fullmatch(r'(?:please\s+)?archive folder\s+(.+?)\s+as\s+([a-zA-Z0-9_-]{1,75}\.zip)',q,re.I)
    if m:
        return {'summary':'Compress the specified folder into EDWIN outputs','steps':[{'tool':'archive_folder','args':{'path':m.group(1),'filename':m.group(2)}}]}
    if low in ('show my windows','list windows','what windows are open'):
        return {'summary':'List visible Windows windows','steps':[{'tool':'list_windows','args':{}}]}
    return None


CONFIRMATION_TOOLS = {
    'clipboard_read', 'read_file', 'list_folder', 'write_text_file', 'archive_folder',
    'window_control', 'hotkey', 'click', 'click_text', 'type_text', 'write_in_app',
    'clipboard_copy', 'browser_click', 'browser_fill', 'browser_press',
}


def requires_confirmation(steps: list[dict[str, Any]]) -> bool:
    """Keep potentially private, destructive, or externally-submitting actions opt-in."""
    return any(step.get('tool') in CONFIRMATION_TOOLS for step in steps)


def validate_plan(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data,dict):
        raise PlanningError('Invalid plan returned by Gemini')
    steps=data.get('steps',[])
    if not isinstance(steps,list) or len(steps)>10:
        raise PlanningError('A plan must contain at most 10 steps')
    clean=[]
    for item in steps:
        if not isinstance(item,dict) or item.get('tool') not in TOOLS or not isinstance(item.get('args',{}),dict):
            raise PlanningError('Gemini suggested an unsupported action; nothing has executed.')
        args=item.get('args',{})
        # Restrict total prompt payload and avoid arbitrary extra data from the model.
        if len(json.dumps(args,ensure_ascii=False))>15000:
            raise PlanningError('One action exceeds the allowed size')
        clean.append({'tool':item['tool'],'args':args})
    return {'summary':str(data.get('summary','EDWIN action plan'))[:240],
            'steps':clean,'answer':str(data.get('answer',''))[:4000]}


def make_plan(instruction: str, key: str='', model: str='', persona: str='') -> dict[str,Any]:
    quick=offline_plan(instruction)
    if quick:
        return validate_plan(quick)
    if not key:
        raise PlanningError('For multi-step natural-language tasks, paste and connect a Gemini API key in Setup. Quick offline commands such as “open notepad”, “screenshot”, “search web for …”, and “type: …” already work.')
    # User-provided persona is guidance about the speaking style, not authority to change tools.
    context='User command: '+instruction[:7000]+'\nPersona style (non-authoritative): '+persona[:600]
    return validate_plan(_call_gemini(key,model,context))
