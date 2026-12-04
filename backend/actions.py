"""EDWIN desktop actions. These run ONLY after a user reviews and approves a plan.
No shell execution, arbitrary Python execution, credential extraction, or hidden persistence.
"""
from __future__ import annotations
import ipaddress
import json
import os
import re
import shutil
import socket
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

BASE = Path(__file__).resolve().parents[1]
OUTPUTS = BASE / 'outputs'
OUTPUTS.mkdir(exist_ok=True)

APP_ALIASES = {
    'notepad': ['notepad.exe'],
    'calculator': ['calc.exe'],
    'calc': ['calc.exe'],
    'paint': ['mspaint.exe'],
    'file explorer': ['explorer.exe'],
    'explorer': ['explorer.exe'],
    'cmd': ['cmd.exe'],
    'command prompt': ['cmd.exe'],
    'terminal': ['wt.exe'],
    'windows terminal': ['wt.exe'],
    'powershell': ['powershell.exe'],
    'settings': ['ms-settings:'],
    'task manager': ['taskmgr.exe'],
    'control panel': ['control.exe'],
    'device manager': ['devmgmt.msc'],
    'snipping tool': ['snippingtool.exe'],
    'vscode': ['code'],
    'visual studio code': ['code'],
    'chrome': ['chrome'],
    'google chrome': ['chrome'],
    'edge': ['msedge'],
    'microsoft edge': ['msedge'],
    'word': ['winword.exe'],
    'microsoft word': ['winword.exe'],
    'excel': ['excel.exe'],
    'microsoft excel': ['excel.exe'],
    'powerpoint': ['powerpnt.exe'],
    'outlook': ['outlook.exe'],
    'spotify': ['spotify.exe'],
    'discord': ['discord.exe'],
    'vlc': ['vlc.exe'],
    'obs': ['obs64.exe'],
    'steam': ['steam.exe'],
    'camera': ['microsoft.windows.camera:'],
    'clock': ['ms-clock:'],
    'alarms': ['ms-clock:'],
    'store': ['ms-windows-store:'],
    'microsoft store': ['ms-windows-store:'],
    'photos': ['ms-photos:'],
    'maps': ['bingmaps:'],
    'calendar': ['outlookcal:'],
    'mail': ['mailto:'],
    'whatsapp': ['whatsapp:'],
}

TOOLS = {
    'open_app': 'Open any installed Windows app by name (e.g. notepad, calculator, chrome, edge, vscode, spotify, word, excel, explorer, settings, terminal, etc.); args {app: ...}',
    'open_folder': 'Open a user folder in File Explorer (desktop, downloads, documents, pictures, music, videos, or a folder path); args {folder: ...}',
    'open_url': 'Open a website in the default browser; args {url: https://...}',
    'web_search': 'Open a live Google search in the default browser; args {query: ...}',
    'web_search_read': 'Search the live internet and return top snippets/links directly inside EDWIN; args {query: ...}',
    'read_webpage': 'Fetch readable PUBLIC web page text; args {url: https://...}',
    'list_windows': 'List visible desktop window titles; args {}',
    'focus_window': 'Focus one visible desktop window by title; args {title: ...}',
    'window_control': 'Minimize, maximize, restore, close, or focus a visible window; args {action: minimize|maximize|restore|close|focus, title: ...}',
    'media_control': 'Control Windows volume and media playback; args {action: volume_up|volume_down|mute|play_pause|next|prev}',
    'system_status': 'Read live Windows CPU, RAM, disk, and battery status; args {}',
    'type_text': 'Paste text into the current window, or target a visible window by title; args {text: ..., window_title?: ...}',
    'write_in_app': 'Focus (or launch) any desktop app or website like ChatGPT, Notepad, Word, VS Code, or active window and write/paste text into it; args {text: ..., target?: ..., submit?: false}',
    'read_screen': 'Capture and OCR-read visible text on the current screen or a specific window; args {window_title?: ...}',
    'play_youtube': 'Search YouTube for a song/video and open the top video to play immediately; args {query: ...}',
    'hotkey': 'Send common keyboard shortcut to active app; args {keys: ctrl+s|ctrl+v|ctrl+a|ctrl+c|ctrl+l|ctrl+w|ctrl+n|ctrl+z|ctrl+y|ctrl+t|ctrl+shift+t|alt+tab|alt+f4|win+d|win+e|win+r|win+i|win+s|win+l|win+up|win+down|win+left|win+right|enter|tab|esc|f5|f11|space}',
    'click': 'Click screen point in pixels; args {x: 300, y: 250}',
    'click_text': 'Click any visible button, link, tab, or text label on screen using UI Automation or Windows OCR; args {label: ..., window_title?: ...}',
    'scroll': 'Scroll active window up/down; args {amount: -5}',
    'wait': 'Wait up to five seconds; args {seconds: 1}',
    'screenshot': 'Capture desktop screenshot for user review; args {}',
    'clipboard_copy': 'Copy user-provided text to clipboard; args {text: ...}',
    'clipboard_read': 'Read the current clipboard contents, only after explicit user approval; args {}',
    'read_file': 'Read a user-selected local text file, max 200 KB; args {path: ...}',
    'list_folder': 'List a user-selected local folder; args {path: ...}',
    'write_text_file': 'Create a text file in the EDWIN outputs folder only; args {filename: report.txt, text: ...}',
    'browser_open': 'Open website in an isolated Playwright-controlled Chromium window; args {url: https://...}',
    'browser_read': 'Read the current automated browser page title, text, and visible controls; args {}',
    'browser_click': 'Click matching CSS selector in automated browser; args {selector: ...}',
    'browser_fill': 'Fill matching CSS input in automated browser; args {selector: ..., text: ...}',
    'browser_press': 'Press keyboard in automated browser; args {key: Enter|Tab|Control+A|Escape}',
    'browser_screenshot': 'Capture automated browser page for user review; args {}',
    'archive_folder': 'Recursively compress an explicitly specified folder to a NEW ZIP in EDWIN outputs; args {path: absolute folder, filename: backup.zip}. No passwords via Gemini prompts; encrypted backups use the local CLI.',
    'search_memory': 'Search user-saved local EDWIN memory notes; args {query: ...}. Requires explicit approval.',
}

# These are deliberately disallowed even when the AI suggests them.
HOTKEYS = {
    'ctrl+c': ('ctrl', 'c'), 'ctrl+v': ('ctrl', 'v'),
    'ctrl+a': ('ctrl', 'a'), 'ctrl+s': ('ctrl', 's'),
    'ctrl+l': ('ctrl', 'l'), 'ctrl+t': ('ctrl', 't'),
    'ctrl+w': ('ctrl', 'w'), 'ctrl+n': ('ctrl', 'n'),
    'ctrl+z': ('ctrl', 'z'), 'ctrl+y': ('ctrl', 'y'),
    'ctrl+shift+t': ('ctrl', 'shift', 't'),
    'alt+tab': ('alt', 'tab'), 'alt+f4': ('alt', 'f4'),
    'win+d': ('win', 'd'), 'win+e': ('win', 'e'),
    'win+r': ('win', 'r'), 'win+i': ('win', 'i'),
    'win+s': ('win', 's'), 'win+l': ('win', 'l'),
    'win+up': ('win', 'up'), 'win+down': ('win', 'down'),
    'win+left': ('win', 'left'), 'win+right': ('win', 'right'),
    'enter': ('enter',), 'tab': ('tab',), 'esc': ('esc',),
    'f5': ('f5',), 'f11': ('f11',), 'space': ('space',),
}


def validate_url(raw: str, *, read: bool = False) -> str:
    value = str(raw or '').strip()
    if len(value) > 2048:
        raise ValueError('URL too long')
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('Only ordinary HTTP(S) URLs without credentials are allowed')
    if read:
        host = parsed.hostname.strip('.').lower()
        if host in ('localhost',) or host.endswith('.local') or host.endswith('.internal'):
            raise ValueError('Local/internal addresses cannot be fetched')
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        for family, _, _, _, address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
            addr = ipaddress.ip_address(address[0])
            if not addr.is_global:
                raise ValueError('Only public internet addresses may be fetched')
    return value


def _desktop():
    if os.name != 'nt':
        raise RuntimeError('Desktop actions require Windows. The app UI and API may be tested on other systems.')
    import pyautogui
    pyautogui.FAILSAFE = True  # move mouse to a screen corner to emergency-stop automation
    pyautogui.PAUSE = .13
    return pyautogui


def _visible_windows() -> list[dict[str, Any]]:
    if os.name != 'nt':
        return []
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found: list[dict[str, Any]] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    @callback_type
    def callback(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if 0 < n < 1000:
            text = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, text, n + 1)
            title = text.value.strip()
            if title:
                found.append({'hwnd': int(hwnd), 'title': title[:180]})
        return True
    user32.EnumWindows(callback, 0)
    return found[:100]


def _match_visible_window(title: str) -> dict[str, Any]:
    if not title or len(title) > 180:
        raise ValueError('Enter a window title of 1..180 characters')
    windows = _visible_windows()
    exact = [window for window in windows if window['title'].casefold() == title.casefold()]
    matches = exact or [window for window in windows if title.casefold() in window['title'].casefold()]
    if not matches:
        raise ValueError('Visible window not found: ' + title)
    if len(matches) > 1:
        raise ValueError('Window title is ambiguous; use a more specific title')
    return matches[0]


class BrowserSession:
    """One isolated Chromium per approved job. Web logins are not imported from real Chrome."""
    def __init__(self):
        self.playwright = None
        self.browser = None
        self.page = None

    def ensure(self):
        if self.page and not self.page.is_closed():
            return self.page
        try:
            from playwright.sync_api import sync_playwright
            self.playwright = sync_playwright().start()
            self.browser = self.playwright.chromium.launch(headless=False)
            self.page = self.browser.new_page(accept_downloads=False)
            self.page.set_default_timeout(12000)
            return self.page
        except Exception as exc:
            self.close()
            raise RuntimeError('Browser automation needs Playwright Chromium. Run INSTALL_BROWSER_AUTOMATION.bat. '+str(exc)[:160]) from exc

    def close(self):
        try:
            if self.browser:
                self.browser.close()
        except Exception:
            pass
        try:
            if self.playwright:
                self.playwright.stop()
        except Exception:
            pass
        self.browser = self.page = self.playwright = None


def _resolve_app_command(app: str) -> str | None:
    clean=app.strip().lower()
    alias=APP_ALIASES.get(clean)
    command=alias[0] if alias else (clean if clean.endswith('.exe') else clean+'.exe')
    if command.endswith(':') or ':' in command:
        return command
    windir=Path(os.environ.get('WINDIR',r'C:\Windows'))
    pf=Path(os.environ.get('PROGRAMFILES',r'C:\Program Files'))
    pf86=Path(os.environ.get('PROGRAMFILES(X86)',r'C:\Program Files (x86)'))
    local=Path(os.environ.get('LOCALAPPDATA',str(Path.home()/'AppData'/'Local')))
    roaming=Path(os.environ.get('APPDATA',str(Path.home()/'AppData'/'Roaming')))
    candidates={
        'notepad':[windir/'System32'/'notepad.exe'],
        'calculator':[windir/'System32'/'calc.exe'],
        'calc':[windir/'System32'/'calc.exe'],
        'paint':[windir/'System32'/'mspaint.exe'],
        'file explorer':[windir/'explorer.exe',windir/'System32'/'explorer.exe'],
        'explorer':[windir/'explorer.exe',windir/'System32'/'explorer.exe'],
        'task manager':[windir/'System32'/'taskmgr.exe'],
        'control panel':[windir/'System32'/'control.exe'],
        'snipping tool':[windir/'System32'/'SnippingTool.exe'],
        'powershell':[windir/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'],
        'cmd':[windir/'System32'/'cmd.exe'],
        'command prompt':[windir/'System32'/'cmd.exe'],
        'chrome':[pf/'Google'/'Chrome'/'Application'/'chrome.exe',
                  pf86/'Google'/'Chrome'/'Application'/'chrome.exe',
                  local/'Google'/'Chrome'/'Application'/'chrome.exe'],
        'google chrome':[pf/'Google'/'Chrome'/'Application'/'chrome.exe',
                         pf86/'Google'/'Chrome'/'Application'/'chrome.exe',
                         local/'Google'/'Chrome'/'Application'/'chrome.exe'],
        'edge':[pf86/'Microsoft'/'Edge'/'Application'/'msedge.exe',
                pf/'Microsoft'/'Edge'/'Application'/'msedge.exe'],
        'microsoft edge':[pf86/'Microsoft'/'Edge'/'Application'/'msedge.exe',
                          pf/'Microsoft'/'Edge'/'Application'/'msedge.exe'],
        'vscode':[local/'Programs'/'Microsoft VS Code'/'Code.exe',
                  pf/'Microsoft VS Code'/'Code.exe'],
        'visual studio code':[local/'Programs'/'Microsoft VS Code'/'Code.exe',
                              pf/'Microsoft VS Code'/'Code.exe'],
        'spotify':[roaming/'Spotify'/'Spotify.exe',local/'Microsoft'/'WindowsApps'/'Spotify.exe'],
        'discord':[local/'Discord'/'Update.exe'],
        'vlc':[pf/'VideoLAN'/'VLC'/'vlc.exe',pf86/'VideoLAN'/'VLC'/'vlc.exe'],
        'obs':[pf/'obs-studio'/'bin'/'64bit'/'obs64.exe'],
        'steam':[pf86/'Steam'/'steam.exe',pf/'Steam'/'steam.exe'],
    }
    for path in candidates.get(clean,[]):
        if path.is_file():
            return str(path)
    found=shutil.which(command) or shutil.which(clean)
    if found:
        return found
    if os.name=='nt':
        try:
            import winreg
            exe_name=Path(command).name
            for root in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(root,rf'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}') as k:
                        val,_=winreg.QueryValueEx(k,'')
                        if val and Path(val.strip('"')).exists():
                            return val.strip('"')
                except OSError:
                    pass
        except Exception:
            pass
        for menu in (Path(os.environ.get('ProgramData',r'C:\ProgramData'))/'Microsoft'/'Windows'/'Start Menu'/'Programs',
                     roaming/'Microsoft'/'Windows'/'Start Menu'/'Programs'):
            if menu.is_dir():
                for lnk in menu.rglob('*.lnk'):
                    if clean in lnk.stem.lower():
                        return str(lnk)
    return None


def _wait_for_app_launch(app: str, command: str, timeout: float = 6.0) -> None:
    """Wait for a live process (and a visible Notepad window) before reporting success."""
    import psutil

    expected = Path(command).name.casefold()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        running = False
        for process in psutil.process_iter(['name', 'exe']):
            try:
                info = process.info
                names = {
                    Path(str(info.get('name') or '')).name.casefold(),
                    Path(str(info.get('exe') or '')).name.casefold(),
                }
                if expected in names:
                    running = True
                    break
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        if running:
            if app == 'notepad' and not any('notepad' in w['title'].casefold() for w in _visible_windows()):
                time.sleep(.2)
                continue
            return
        time.sleep(.2)
    raise TimeoutError(f'Windows did not confirm that {app} opened.')


def _save_image(image_bytes: bytes, prefix: str) -> dict[str, Any]:
    import uuid
    name = f'{prefix}_{int(time.time())}_{uuid.uuid4().hex[:5]}.png'
    path = OUTPUTS / name
    path.write_bytes(image_bytes)
    return {'message': f'Screenshot saved to {path}', 'image': '/output/' + name}


def do_action(name: str, args: dict[str, Any], browser: BrowserSession) -> dict[str, Any]:
    if name not in TOOLS:
        raise ValueError('Tool is not permitted: ' + name)
    a = args or {}
    if not isinstance(a, dict):
        raise ValueError('Tool arguments must be an object')
    if name == 'wait':
        seconds = min(5, max(0, float(a.get('seconds', 1))))
        time.sleep(seconds)
        return {'message': f'Waited {seconds:g} seconds'}
    if name == 'open_app':
        app = str(a.get('app', '')).strip().lower()
        if not app or len(app) > 80 or any(ch in app for ch in '&|;<>`$"\\\n\r'):
            raise ValueError('Enter a valid Windows application name')
        if os.name != 'nt': raise RuntimeError('Windows only')
        cmd=_resolve_app_command(app)
        if not cmd:
            raise FileNotFoundError(f'{app} is not installed or its launcher could not be found.')
        os.startfile(cmd)  # type: ignore[attr-defined]
        _wait_for_app_launch(app, cmd)
        return {'message': f'Opened {app}'}
    if name == 'open_folder':
        if os.name != 'nt': raise RuntimeError('Windows only')
        raw = str(a.get('folder', 'desktop')).strip()
        shortcuts = {
            'desktop': Path.home() / 'Desktop',
            'downloads': Path.home() / 'Downloads',
            'documents': Path.home() / 'Documents',
            'pictures': Path.home() / 'Pictures',
            'music': Path.home() / 'Music',
            'videos': Path.home() / 'Videos',
            'home': Path.home(),
        }
        target = shortcuts.get(raw.lower()) or Path(raw).expanduser().resolve()
        if not target.is_dir():
            raise FileNotFoundError('Folder does not exist: ' + str(target))
        os.startfile(str(target))  # type: ignore[attr-defined]
        return {'message': f'Opened folder {target}'}
    if name == 'window_control':
        if os.name != 'nt': raise RuntimeError('Windows only')
        import ctypes
        action = str(a.get('action', 'focus')).strip().lower()
        match = _match_visible_window(str(a.get('title', '')).strip())
        hwnd = match['hwnd']
        user32 = ctypes.windll.user32
        if action == 'minimize':
            user32.ShowWindow(hwnd, 6)
        elif action == 'maximize':
            user32.ShowWindow(hwnd, 3)
        elif action == 'restore':
            user32.ShowWindow(hwnd, 9)
        elif action == 'close':
            user32.PostMessageW(hwnd, 0x0010, 0, 0)
        elif action == 'focus':
            user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
        else:
            raise ValueError('Unsupported window action: ' + action)
        return {'message': f'{action.title()}d window: {match["title"]}'}
    if name == 'media_control':
        if os.name != 'nt': raise RuntimeError('Windows only')
        import ctypes
        vk_map = {
            'volume_up': 0xAF, 'volume_down': 0xAE, 'mute': 0xAD,
            'play_pause': 0xB3, 'next': 0xB0, 'prev': 0xB1,
        }
        action = str(a.get('action', '')).strip().lower()
        if action not in vk_map:
            raise ValueError('Unsupported media action: ' + action)
        vk = vk_map[action]
        user32 = ctypes.windll.user32
        repeats = 3 if action in ('volume_up', 'volume_down') else 1
        for _ in range(repeats):
            user32.keybd_event(vk, 0, 0, 0)
            user32.keybd_event(vk, 0, 2, 0)
        return {'message': f'Sent media control: {action}'}
    if name == 'system_status':
        import psutil
        disk = psutil.disk_usage(str(Path.home().anchor or 'C:\\'))
        batt = psutil.sensors_battery()
        info = {
            'cpu_percent': round(psutil.cpu_percent(interval=0.1), 1),
            'memory_percent': round(psutil.virtual_memory().percent, 1),
            'disk_free_gb': round(disk.free / (1024**3), 1),
            'disk_total_gb': round(disk.total / (1024**3), 1),
            'battery_percent': round(batt.percent, 1) if batt else None,
            'charging': bool(batt.power_plugged) if batt else None,
        }
        return {'message': f"CPU {info['cpu_percent']}%, RAM {info['memory_percent']}%, Disk free {info['disk_free_gb']} GB", **info}
    if name == 'web_search_read':
        from .internet import web_search as _live_web_search
        query = str(a.get('query', '')).strip()[:400]
        if not query: raise ValueError('Search query required')
        results = _live_web_search(query, limit=5)
        return {'message': f'Found {len(results)} web results for: {query}', 'results': results}
    if name == 'open_url':
        url = validate_url(a.get('url', ''))
        webbrowser.open_new_tab(url)
        return {'message': 'Opened '+url}
    if name == 'web_search':
        query = str(a.get('query', ''))[:500].strip()
        if not query: raise ValueError('Search query required')
        url = 'https://www.google.com/search?q='+urllib.parse.quote_plus(query)
        webbrowser.open_new_tab(url)
        return {'message': 'Opened web search for: '+query}
    if name == 'read_webpage':
        url = validate_url(a.get('url', ''), read=True)
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 EDWIN-Local-Assistant/3.0'}
        response = None
        for _ in range(6):
            response = requests.get(url, timeout=12, stream=True, allow_redirects=False, headers=headers)
            if response.is_redirect and response.headers.get('Location'):
                nxt = urllib.parse.urljoin(url, response.headers['Location'])
                response.close()
                url = validate_url(nxt, read=True)
                continue
            break
        assert response is not None
        try:
            if response.is_redirect:
                raise ValueError('Too many redirects while fetching webpage')
            response.raise_for_status()
            ctype = response.headers.get('Content-Type','')
            if 'text/html' not in ctype and 'text/plain' not in ctype:
                raise ValueError('Only text and HTML pages are readable')
            raw = response.raw.read(300000, decode_content=True)
        finally:
            response.close()
        soup = BeautifulSoup(raw, 'html.parser')
        published_at = ''
        for selector, attr in (
            ('meta[property="article:published_time"]', 'content'),
            ('meta[property="og:published_time"]', 'content'),
            ('meta[name="datePublished"]', 'content'),
            ('meta[name="pubdate"]', 'content'),
            ('meta[name="date"]', 'content'),
            ('meta[itemprop="datePublished"]', 'content'),
            ('time[datetime]', 'datetime'),
        ):
            date_node = soup.select_one(selector)
            value = str(date_node.get(attr, '')).strip() if date_node else ''
            if value:
                published_at = value[:80]
                break
        if not published_at:
            for node in soup.select('script[type="application/ld+json"]'):
                try:
                    structured = json.loads(node.string or node.get_text())
                except (TypeError, ValueError):
                    continue
                pending = [structured]
                while pending and not published_at:
                    value = pending.pop()
                    if isinstance(value, dict):
                        date_value = value.get('datePublished')
                        if isinstance(date_value, str) and date_value.strip():
                            published_at = date_value.strip()[:80]
                            break
                        pending.extend(child for child in value.values() if isinstance(child, (dict, list)))
                    elif isinstance(value, list):
                        pending.extend(value)
                if published_at:
                    break
        for node in soup(['script','style','nav','footer','aside','noscript']): node.decompose()
        main = soup.select_one('article') or soup.select_one('main') or soup
        txt = ' '.join(main.get_text(' ', strip=True).split())[:7500]
        if len(txt) < 120 and main is not soup:
            txt = ' '.join(soup.get_text(' ', strip=True).split())[:7500]
        return {
            'message':'Fetched public page',
            'url':url,
            'title':soup.title.get_text(strip=True) if soup.title else '',
            'text':txt,
            'published_at':published_at,
        }
    if name == 'list_windows':
        windows = _visible_windows()
        return {'message':f'{len(windows)} visible windows', 'windows':[x['title'] for x in windows]}
    if name == 'focus_window':
        if os.name != 'nt': raise RuntimeError('Windows only')
        import ctypes
        match = _match_visible_window(str(a.get('title', '')).strip())
        hwnd = match['hwnd']
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 9)
        if not user32.SetForegroundWindow(hwnd):
            raise RuntimeError('Windows did not permit focus change. Select the window manually.')
        return {'message':'Focused '+match['title']}
    if name == 'type_text':
        text = str(a.get('text', ''))
        if not text.strip(): raise ValueError('Text to type cannot be empty')
        if len(text) > 8000: raise ValueError('Maximum 8,000 characters per typing action')
        pg = _desktop()
        title = str(a.get('window_title', '')).strip()
        match = None
        if title:
            if os.name != 'nt': raise RuntimeError('Target-window typing requires Windows')
            import ctypes
            match = _match_visible_window(title)
            target_hwnd = match['hwnd']
            user32 = ctypes.windll.user32
            user32.ShowWindow(target_hwnd, 9)
            if not user32.SetForegroundWindow(target_hwnd):
                raise RuntimeError('Windows did not permit focus change. Select the target window manually.')
            time.sleep(1)
            if user32.GetForegroundWindow() != target_hwnd:
                raise RuntimeError('Target window lost focus; no text was pasted')
        else:
            # Approval happens in EDWIN; allow time to focus the intended destination window.
            time.sleep(3)
        import pyperclip
        previous = None
        try: previous = pyperclip.paste()
        except Exception: pass
        try:
            pyperclip.copy(text)
            pg.hotkey('ctrl','v')
            time.sleep(.25)
        finally:
            if previous is not None:
                try: pyperclip.copy(previous)
                except Exception: pass
        destination = f' into {match["title"]}' if match else ' into the active window'
        return {'message':f'Typed {len(text)} characters{destination}'}
    if name == 'hotkey':
        keys = str(a.get('keys','')).lower().replace(' ','')
        if keys not in HOTKEYS: raise ValueError('Shortcut not allowed: '+keys)
        pg = _desktop(); pg.hotkey(*HOTKEYS[keys]); return {'message':'Pressed '+keys}
    if name == 'click':
        pg = _desktop(); x,y=int(a.get('x',-1)),int(a.get('y',-1))
        w,h=pg.size()
        if not 0 <= x < w or not 0 <= y < h: raise ValueError('Click coordinates outside the screen')
        pg.click(x,y);return {'message':f'Clicked ({x}, {y})'}
    if name == 'scroll':
        pg = _desktop(); amount=max(-20,min(20,int(a.get('amount',-3))))
        pg.scroll(amount);return {'message':f'Scrolled {amount}'}
    if name == 'screenshot':
        pg = _desktop(); import io
        buff=io.BytesIO();pg.screenshot().save(buff,format='PNG')
        return _save_image(buff.getvalue(),'desktop')
    if name == 'clipboard_read':
        import pyperclip
        return {'message':'Read clipboard after approval','text':str(pyperclip.paste())[:12000]}
    if name == 'clipboard_copy':
        import pyperclip
        text=str(a.get('text',''))
        if len(text)>16000: raise ValueError('Maximum 16,000 characters')
        pyperclip.copy(text);return {'message':f'Copied {len(text)} characters to clipboard'}
    if name == 'archive_folder':
        from .archive_tools import create_archive
        folder=Path(str(a.get('path',''))).expanduser().resolve()
        filename=str(a.get('filename','')).strip()
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,75}\.zip',filename):
            raise ValueError('Archive output must be a simple .zip filename')
        if not folder.is_dir():raise ValueError('Select an existing folder')
        # Avoid unexpectedly huge agent-initiated backups; CLI has no such limit.
        files=[p for p in folder.rglob('*') if p.is_file() and not p.is_symlink()]
        if len(files)>3000 or sum(p.stat().st_size for p in files)>1_000_000_000:
            raise ValueError('Agent archive limit: 3,000 files / 1 GB. Use the CLI for larger folders.')
        result=create_archive(folder,OUTPUTS/filename,fmt='zip',threads=4)
        return {'message':'Archive created; SHA-256 and JSONL log saved to outputs', 'file':filename,
                'sha256':result['archive_sha256'],'count':result['file_count']}
    if name == 'search_memory':
        from .memory_store import MemoryStore
        store=MemoryStore(Path(os.environ.get('EDWIN_DATA_DIR',Path.home()/'.edwin-assistant'))/'memory.sqlite3')
        query=str(a.get('query','')).strip()
        if not query:raise ValueError('Memory query required')
        return {'message':'Matching saved notes', 'matches':store.search(query,limit=10)}
    if name == 'read_file':
        p=Path(str(a.get('path',''))).expanduser().resolve()
        if not p.is_file() or p.stat().st_size>200000: raise ValueError('Choose an existing text file under 200 KB')
        if p.suffix.lower() not in ('.txt','.md','.csv','.json','.py','.js','.html','.css','.log','.yaml','.yml','.xml'):
            raise ValueError('Only common text/code files can be read')
        return {'message':'Read '+p.name,'text':p.read_text(encoding='utf-8',errors='replace')[:12000]}
    if name == 'list_folder':
        p=Path(str(a.get('path','~'))).expanduser().resolve()
        if not p.is_dir():raise ValueError('Folder does not exist')
        entries=[{'name':x.name,'folder':x.is_dir()} for x in sorted(p.iterdir(),key=lambda x:x.name.lower())][:100]
        return {'message':'Listed '+str(p),'entries':entries}
    if name == 'write_text_file':
        filename=str(a.get('filename','')).strip()
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 _.-]{0,110}\.(txt|md|csv|json|html|py)',filename,re.I):
            raise ValueError('Use a simple filename ending in .txt, .md, .csv, .json, .html, or .py')
        text=str(a.get('text',''))
        if len(text)>100000:raise ValueError('File content too large')
        path=OUTPUTS/filename
        if path.exists():raise ValueError('File already exists (will not overwrite): '+filename)
        path.write_text(text,encoding='utf-8')
        return {'message':f'Created {path}', 'file':'/output/'+filename}
    if name == 'browser_open':
        url=validate_url(a.get('url',''))
        page=browser.ensure();page.goto(url,wait_until='domcontentloaded',timeout=24000)
        return {'message':'Opened '+page.url,'title':page.title()}
    if name == 'browser_read':
        if not browser.page: raise ValueError('Open a website in automated browser first')
        page=browser.page
        text=page.locator('body').inner_text(timeout=10000)[:7000]
        return {'message':'Read automated browser page','url':page.url,'title':page.title(),'text':text}
    if name == 'browser_click':
        if not browser.page:raise ValueError('Open a website in automated browser first')
        selector=str(a.get('selector',''))[:250]
        if not selector:raise ValueError('CSS selector required')
        browser.page.locator(selector).first.click(timeout=12000)
        return {'message':'Clicked '+selector,'url':browser.page.url}
    if name == 'browser_fill':
        if not browser.page:raise ValueError('Open a website in automated browser first')
        selector=str(a.get('selector',''))[:250];text=str(a.get('text',''))[:8000]
        browser.page.locator(selector).first.fill(text,timeout=12000)
        return {'message':f'Filled {selector} with {len(text)} characters'}
    if name == 'browser_press':
        if not browser.page:raise ValueError('Open a website in automated browser first')
        key=str(a.get('key',''))
        if key not in ('Enter','Tab','Escape','Control+A','ArrowDown','ArrowUp'):
            raise ValueError('Key not permitted')
        browser.page.keyboard.press(key)
        return {'message':'Pressed '+key+' in browser'}
    if name == 'browser_screenshot':
        if not browser.page:raise ValueError('Open a website in automated browser first')
        return _save_image(browser.page.screenshot(full_page=False),'browser')
    if name == 'read_screen':
        from .screen_vision import read_screen_text
        return read_screen_text(str(a.get('window_title', '')).strip(), desktop_fn=_desktop)
    if name == 'click_text':
        from .screen_vision import click_on_text
        return click_on_text(
            str(a.get('label', '')).strip(),
            str(a.get('window_title', '')).strip(),
            desktop_fn=_desktop,
        )
    if name == 'play_youtube':
        from .screen_vision import play_youtube_video
        return play_youtube_video(str(a.get('query', '')).strip())
    if name == 'write_in_app':
        from .screen_vision import smart_write
        return smart_write(
            str(a.get('text', '')),
            str(a.get('target', '')).strip(),
            submit=bool(a.get('submit', False)),
            resolve_app_fn=_resolve_app_command,
            desktop_fn=_desktop,
        )
    raise ValueError('Unknown tool')
