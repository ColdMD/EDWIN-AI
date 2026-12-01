"""Screen reading (Windows OCR), visual element clicking, UIAutomation smart writing, and YouTube playback."""
from __future__ import annotations

import base64
import io
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any, Callable

import requests

_OCR_WORDS_PS_SCRIPT = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation.UniversalApiContract, ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:EDWIN_OCR_IMG)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('en-US'))
}
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$stream.Dispose()
$outLines = @()
foreach ($line in $result.Lines) {
    $words = @()
    foreach ($w in $line.Words) {
        $r = $w.BoundingRect
        $words += [pscustomobject]@{
            t = $w.Text
            x = [int]$r.X
            y = [int]$r.Y
            w = [int]$r.Width
            h = [int]$r.Height
        }
    }
    $outLines += [pscustomobject]@{
        text = $line.Text
        words = $words
    }
}
$outLines | ConvertTo-Json -Depth 4 -Compress
""".strip()

_UIA_FOCUS_EDIT_PS = r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$hwnd = [IntPtr]::new([long]$env:EDWIN_TARGET_HWND)
$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
if ($null -eq $root) { exit 1 }
$condEdit = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Edit
)
$condDoc = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Document
)
$orCond = [System.Windows.Automation.OrCondition]::new($condEdit, $condDoc)
$els = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $orCond)
$best = $null
$bestArea = -1
foreach ($el in $els) {
    try {
        if ($el.Current.IsOffscreen -or -not $el.Current.IsEnabled) { continue }
        $r = $el.Current.BoundingRectangle
        if ($r.Width -le 10 -or $r.Height -le 10) { continue }
        $area = $r.Width * $r.Height
        if ($area -gt $bestArea) {
            $bestArea = $area
            $best = $el
        }
    } catch {}
}
if ($null -eq $best) { exit 2 }
try { $best.SetFocus() } catch {}
$rect = $best.Current.BoundingRectangle
$cx = [int]($rect.Left + ($rect.Width / 2))
$cy = [int]($rect.Top + [Math.Min($rect.Height / 2, 40))
Write-Output ("$cx,$cy")
""".strip()

_UIA_CLICK_TARGET_PS = r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$hwnd = [IntPtr]::new([long]$env:EDWIN_TARGET_HWND)
$root = if ($hwnd -ne [IntPtr]::Zero) {
    [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
} else {
    [System.Windows.Automation.AutomationElement]::RootElement
}
if ($null -eq $root) { exit 1 }
$needle = ($env:EDWIN_CLICK_LABEL).Trim().ToLowerInvariant()
$els = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$bestExact = $null
$bestPartial = $null
foreach ($el in $els) {
    try {
        if ($el.Current.IsOffscreen -or -not $el.Current.IsEnabled) { continue }
        $name = ($el.Current.Name | Out-String).Trim()
        if (-not $name) { continue }
        $low = $name.ToLowerInvariant()
        $r = $el.Current.BoundingRectangle
        if ($r.Width -le 4 -or $r.Height -le 4 -or [double]::IsInfinity($r.Left)) { continue }
        $ct = $el.Current.ControlType.ProgrammaticName
        $interactive = $ct -match 'Button|MenuItem|Hyperlink|Link|TabItem|CheckBox|RadioButton|ListItem|TreeItem|Edit|ComboBox'
        if (-not $interactive) { continue }
        $pt = "$([int]($r.Left + $r.Width / 2)),$([int]($r.Top + $r.Height / 2)),$name"
        if ($low -eq $needle) { $bestExact = $pt; break }
        if (-not $bestPartial -and $low.Contains($needle)) { $bestPartial = $pt }
    } catch {}
}
if ($bestExact) { Write-Output $bestExact; exit 0 }
if ($bestPartial) { Write-Output $bestPartial; exit 0 }
exit 2
""".strip()

_UIA_SUMMARY_PS = r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$hwnd = [IntPtr]::new([long]$env:EDWIN_TARGET_HWND)
$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
if ($null -eq $root) { exit 1 }
$els = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$items = New-Object System.Collections.Generic.List[string]
$seen = New-Object System.Collections.Generic.HashSet[string]
foreach ($el in $els) {
    if ($items.Count -ge 25) { break }
    try {
        if ($el.Current.IsOffscreen) { continue }
        $name = ($el.Current.Name | Out-String).Trim()
        if (-not $name -or $name.Length -gt 80) { continue }
        $ct = ($el.Current.ControlType.ProgrammaticName -replace '^ControlType\.', '')
        if ($ct -match 'Button|TabItem|MenuItem|Edit|Hyperlink|Text') {
            $entry = "${ct}: $name"
            if ($seen.Add($entry)) { $items.Add($entry) }
        }
    } catch {}
}
Write-Output ($items -join " | ")
""".strip()


def ocr_image_detailed(image_path: Path) -> list[dict[str, Any]]:
    """Return OCR lines with word bounding boxes from Windows built-in WinRT OCR."""
    if os.name != 'nt':
        raise RuntimeError('Screen reading via Windows OCR requires Windows 10/11.')
    proc = subprocess.run(
        ['powershell', '-NoProfile', '-Command', _OCR_WORDS_PS_SCRIPT],
        env={**os.environ, 'EDWIN_OCR_IMG': str(image_path)},
        capture_output=True,
        text=True,
        timeout=25,
    )
    if proc.returncode != 0:
        raise RuntimeError('Windows OCR failed: ' + (proc.stderr or '')[-200:])
    raw = proc.stdout.strip()
    if not raw:
        return []
    parsed = json.loads(raw)
    if isinstance(parsed, dict):
        return [parsed]
    return parsed if isinstance(parsed, list) else []


def ocr_image(image_path: Path) -> str:
    """Extract plain text lines from an image using Windows built-in WinRT OCR."""
    lines = [str(item.get('text', '')).strip() for item in ocr_image_detailed(image_path)]
    return '\n'.join(ln for ln in lines if ln)


def _visible_windows_list() -> list[dict[str, Any]]:
    if os.name != 'nt':
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[dict[str, Any]] = []
    cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @cb_type
    def callback(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if 0 < n < 1000:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value.strip()
            if title:
                found.append({'hwnd': int(hwnd), 'title': title[:180]})
        return True

    user32.EnumWindows(callback, 0)
    return found[:120]


def _foreground_window_info() -> dict[str, Any]:
    if os.name != 'nt':
        return {'hwnd': 0, 'title': ''}
    import ctypes

    user32 = ctypes.windll.user32
    hwnd = int(user32.GetForegroundWindow())
    if not hwnd:
        return {'hwnd': 0, 'title': ''}
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return {'hwnd': hwnd, 'title': ''}
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return {'hwnd': hwnd, 'title': buf.value.strip()[:180]}


def _window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if os.name != 'nt' or not hwnd:
        return None
    import ctypes
    from ctypes import wintypes

    rect = wintypes.RECT()
    if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w > 20 and h > 20:
            return int(rect.left), int(rect.top), int(w), int(h)
    return None


def _force_foreground(hwnd: int) -> bool:
    """Reliably bring a visible window to the foreground on Windows."""
    if os.name != 'nt' or not hwnd:
        return False
    import ctypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    else:
        user32.ShowWindow(hwnd, 5)  # SW_SHOW

    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return True
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    cur_tid = kernel32.GetCurrentThreadId()
    attached = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        user32.BringWindowToTop(hwnd)
        ok = bool(user32.SetForegroundWindow(hwnd))
    finally:
        if attached:
            user32.AttachThreadInput(cur_tid, fg_tid, False)
    if not ok:
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        ok = bool(user32.SetForegroundWindow(hwnd))
    return ok or user32.GetForegroundWindow() == hwnd


def find_best_window(target: str, *, skip_edwin: bool = True) -> dict[str, Any] | None:
    """Find the best matching visible window by exact, prefix, or partial title."""
    needle = target.strip().casefold()
    if not needle:
        return None
    windows = _visible_windows_list()
    if skip_edwin:
        windows = [w for w in windows if 'edwin windows companion' not in w['title'].casefold()]
    exact = [w for w in windows if w['title'].casefold() == needle]
    if exact:
        return exact[0]
    starts = [w for w in windows if w['title'].casefold().startswith(needle)]
    if starts:
        return starts[0]
    contains = [w for w in windows if needle in w['title'].casefold()]
    if contains:
        return contains[0]
    return None


def _focus_editable_point(hwnd: int) -> tuple[int, int] | None:
    if os.name != 'nt' or not hwnd:
        return None
    try:
        proc = subprocess.run(
            ['powershell', '-NoProfile', '-Command', _UIA_FOCUS_EDIT_PS],
            env={**os.environ, 'EDWIN_TARGET_HWND': str(hwnd)},
            capture_output=True,
            text=True,
            timeout=6,
        )
        if proc.returncode == 0 and ',' in proc.stdout:
            x_s, y_s = proc.stdout.strip().splitlines()[-1].split(',', 1)
            return int(x_s), int(y_s)
    except Exception:
        pass
    return None


def _uia_window_controls(hwnd: int) -> str:
    if os.name != 'nt' or not hwnd:
        return ''
    try:
        proc = subprocess.run(
            ['powershell', '-NoProfile', '-Command', _UIA_SUMMARY_PS],
            env={**os.environ, 'EDWIN_TARGET_HWND': str(hwnd)},
            capture_output=True,
            text=True,
            timeout=6,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()[:1200]
    except Exception:
        pass
    return ''


def _ocr_find_phrase_center(lines: list[dict[str, Any]], label: str, offset_x: int = 0, offset_y: int = 0) -> tuple[int, int] | None:
    """Find center (x, y) of a visible text label in OCR word bounding boxes."""
    needle = ' '.join(label.lower().split())
    if not needle:
        return None
    tokens = needle.split()
    for line in lines:
        words = line.get('words') or []
        if not words:
            continue
        word_texts = [str(w.get('t', '')).lower() for w in words]
        # Multi-word contiguous match
        if len(tokens) > 1 and len(words) >= len(tokens):
            for i in range(len(words) - len(tokens) + 1):
                joined = ' '.join(word_texts[i : i + len(tokens)])
                if needle == joined or needle in joined:
                    slice_w = words[i : i + len(tokens)]
                    left = min(w['x'] for w in slice_w)
                    top = min(w['y'] for w in slice_w)
                    right = max(w['x'] + w['w'] for w in slice_w)
                    bottom = max(w['y'] + w['h'] for w in slice_w)
                    return offset_x + (left + right) // 2, offset_y + (top + bottom) // 2
        # Single-word or partial line match
        for w in words:
            wt = str(w.get('t', '')).lower().strip('.,:;!?()[]{}"\'')
            if wt == needle or (len(needle) >= 3 and needle in wt):
                return offset_x + w['x'] + w['w'] // 2, offset_y + w['y'] + w['h'] // 2
    return None


def click_on_text(label: str, window_title: str = '', *, desktop_fn: Callable[[], Any] | None = None) -> dict[str, Any]:
    """Click a visible button, link, tab, or text label anywhere on screen via UIA or OCR."""
    target_label = ' '.join(str(label or '').split())[:120]
    if not target_label:
        raise ValueError('Specify what text or button to click')
    if os.name != 'nt':
        raise RuntimeError('Visual screen clicking requires Windows.')

    pg = desktop_fn() if desktop_fn else __import__('pyautogui')
    if desktop_fn is None:
        pg.FAILSAFE = True

    hwnd = 0
    region = None
    offset_x, offset_y = 0, 0
    if window_title.strip():
        win = find_best_window(window_title, skip_edwin=False)
        if not win:
            raise ValueError('Visible window not found: ' + window_title)
        _force_foreground(win['hwnd'])
        time.sleep(0.35)
        hwnd = win['hwnd']
        region = _window_rect(hwnd)
        if region:
            offset_x, offset_y = region[0], region[1]
    else:
        fg = _foreground_window_info()
        if 'edwin windows companion' in fg.get('title', '').casefold():
            candidates = [w for w in _visible_windows_list() if 'edwin windows companion' not in w['title'].casefold()]
            if candidates:
                hwnd = candidates[0]['hwnd']
                _force_foreground(hwnd)
                time.sleep(0.3)
        else:
            hwnd = fg.get('hwnd', 0)

    # 1. Try Windows UIAutomation interactive element match first
    try:
        proc = subprocess.run(
            ['powershell', '-NoProfile', '-Command', _UIA_CLICK_TARGET_PS],
            env={**os.environ, 'EDWIN_TARGET_HWND': str(hwnd), 'EDWIN_CLICK_LABEL': target_label},
            capture_output=True,
            text=True,
            timeout=7,
        )
        if proc.returncode == 0 and ',' in proc.stdout:
            parts = proc.stdout.strip().splitlines()[-1].split(',', 2)
            x, y = int(parts[0]), int(parts[1])
            matched_name = parts[2] if len(parts) > 2 else target_label
            pg.click(x, y)
            return {'message': f'Clicked "{matched_name}" at ({x}, {y}).', 'x': x, 'y': y, 'method': 'uia'}
    except Exception:
        pass

    # 2. Fallback: Capture screen/window and locate word bounding box via Windows OCR
    with tempfile.TemporaryDirectory(prefix='edwin-click-') as temp_dir:
        img_path = Path(temp_dir) / 'screen.png'
        shot = pg.screenshot(region=region) if region else pg.screenshot()
        shot.save(img_path)
        lines = ocr_image_detailed(img_path)

    pt = _ocr_find_phrase_center(lines, target_label, offset_x=offset_x, offset_y=offset_y)
    if not pt:
        raise ValueError(f'Could not find "{target_label}" on screen.')
    pg.click(pt[0], pt[1])
    return {'message': f'Clicked "{target_label}" at ({pt[0]}, {pt[1]}).', 'x': pt[0], 'y': pt[1], 'method': 'ocr'}


def capture_screen_context(window_title: str = '', *, desktop_fn: Callable[[], Any] | None = None) -> dict[str, Any]:
    """Capture screen screenshot (base64 PNG) + OCR text + UIA controls for multimodal/local analysis."""
    if os.name != 'nt':
        raise RuntimeError('Screen inspection requires Windows.')
    if desktop_fn is None:
        import pyautogui
        pyautogui.FAILSAFE = True
        pg = pyautogui
    else:
        pg = desktop_fn()

    region = None
    fg = _foreground_window_info()
    target_hwnd = fg.get('hwnd', 0)
    active_title = fg.get('title', 'Desktop')

    if window_title.strip():
        win = find_best_window(window_title, skip_edwin=False)
        if not win:
            raise ValueError('Visible window not found: ' + window_title)
        _force_foreground(win['hwnd'])
        time.sleep(0.35)
        target_hwnd = win['hwnd']
        active_title = win['title']
        region = _window_rect(target_hwnd)
    elif 'edwin windows companion' in active_title.casefold():
        # Prefer inspecting what is behind/active alongside EDWIN if EDWIN itself is focused
        candidates = [w for w in _visible_windows_list() if 'edwin windows companion' not in w['title'].casefold()]
        if candidates:
            target_hwnd = candidates[0]['hwnd']
            active_title = candidates[0]['title']

    with tempfile.TemporaryDirectory(prefix='edwin-ocr-') as temp_dir:
        img_path = Path(temp_dir) / 'screen.png'
        shot = pg.screenshot(region=region) if region else pg.screenshot()
        shot.save(img_path)
        text = ocr_image(img_path)
        # Resize PNG slightly if huge for fast multimodal upload
        buf = io.BytesIO()
        try:
            from PIL import Image
            with Image.open(img_path) as im:
                im.thumbnail((1600, 1000))
                im.save(buf, format='PNG', optimize=True)
        except Exception:
            buf.write(img_path.read_bytes())
        b64 = base64.b64encode(buf.getvalue()).decode('ascii')

    controls = _uia_window_controls(target_hwnd)
    return {
        'window': active_title,
        'text': text[:12000],
        'controls': controls,
        'image_b64': b64,
    }


def read_screen_text(window_title: str = '', *, desktop_fn: Callable[[], Any] | None = None) -> dict[str, Any]:
    """Capture the active screen or target window and read visible text via Windows OCR."""
    ctx = capture_screen_context(window_title, desktop_fn=desktop_fn)
    text = ctx['text']
    active_title = ctx['window']
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not text:
        msg = f'I looked at {active_title or "the screen"}, but could not detect readable text.'
    else:
        preview = ' '.join(lines)[:320]
        msg = f'Reading {active_title or "the screen"}: {preview}'
    return {
        'message': msg,
        'window': active_title,
        'text': text,
        'controls': ctx['controls'],
        'line_count': len(lines),
    }


def play_youtube_video(query: str) -> dict[str, Any]:
    """Resolve the top matching YouTube video URL for a song/topic and open it to play."""
    clean = ' '.join(str(query or '').split())[:200]
    if not clean:
        raise ValueError('Specify what to play on YouTube')
    watch_url = ''
    try:
        resp = requests.get(
            'https://www.youtube.com/results',
            params={'search_query': clean},
            headers={
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
                'Accept-Language': 'en-US,en;q=0.9',
            },
            timeout=10,
        )
        if resp.ok:
            ids = re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', resp.text)
            if not ids:
                ids = re.findall(r'/watch\?v=([A-Za-z0-9_-]{11})', resp.text)
            if ids:
                watch_url = f'https://www.youtube.com/watch?v={ids[0]}'
    except Exception:
        watch_url = ''

    if not watch_url:
        watch_url = 'https://www.youtube.com/results?search_query=' + urllib.parse.quote_plus(clean)
    webbrowser.open_new_tab(watch_url)
    return {'message': f'Playing {clean} on YouTube.', 'url': watch_url}


def smart_write(
    text: str,
    target: str = '',
    *,
    submit: bool = False,
    clear_first: bool = False,
    resolve_app_fn: Callable[[str], str | None] | None = None,
    desktop_fn: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Write/paste text into ChatGPT, a named app (launching if closed), or active window."""
    if not str(text or '').strip():
        raise ValueError('Text to write cannot be empty')
    if len(text) > 8000:
        raise ValueError('Maximum 8,000 characters per write action')
    if os.name != 'nt':
        raise RuntimeError('Desktop writing requires Windows.')

    norm_target = target.strip()
    low_target = norm_target.lower()
    pg = desktop_fn() if desktop_fn else __import__('pyautogui')
    if desktop_fn is None:
        pg.FAILSAFE = True

    if low_target in ('chatgpt', 'chat gpt', 'gpt'):
        win = find_best_window('chatgpt')
        if not win:
            url = 'https://chatgpt.com/?q=' + urllib.parse.quote_plus(text)
            webbrowser.open_new_tab(url)
            return {'message': 'Opened ChatGPT with your prompt ready.', 'url': url}
        _force_foreground(win['hwnd'])
        time.sleep(0.45)
        pt = _focus_editable_point(win['hwnd'])
        if pt:
            pg.click(pt[0], pt[1])
            time.sleep(0.15)
        else:
            rect = _window_rect(win['hwnd'])
            if rect:
                left, top, w, h = rect
                pg.click(left + w // 2, top + max(80, h - 135))
                time.sleep(0.15)
    else:
        win = find_best_window(norm_target) if norm_target else None
        if norm_target and not win and resolve_app_fn is not None:
            cmd = resolve_app_fn(norm_target)
            if cmd:
                os.startfile(cmd)  # type: ignore[attr-defined]
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    time.sleep(0.35)
                    win = find_best_window(norm_target)
                    if win:
                        break
        if norm_target and not win:
            raise ValueError('Could not find or open window: ' + norm_target)

        if not win:
            fg = _foreground_window_info()
            if 'edwin windows companion' in fg.get('title', '').casefold():
                candidates = [w for w in _visible_windows_list() if 'edwin windows companion' not in w['title'].casefold()]
                win = candidates[0] if candidates else None

        if win:
            _force_foreground(win['hwnd'])
            time.sleep(0.4)
            pt = _focus_editable_point(win['hwnd'])
            if pt:
                pg.click(pt[0], pt[1])
                time.sleep(0.12)
        else:
            time.sleep(1.5)

    import pyperclip
    previous = None
    try:
        previous = pyperclip.paste()
    except Exception:
        pass
    try:
        if clear_first:
            pg.hotkey('ctrl', 'a')
            time.sleep(0.08)
            pg.press('backspace')
        pyperclip.copy(text)
        pg.hotkey('ctrl', 'v')
        time.sleep(0.2)
        if submit:
            pg.press('enter')
    finally:
        if previous:
            try:
                pyperclip.copy(previous)
            except Exception:
                pass

    dest = f' into {win["title"]}' if win else ' into the active window'
    return {'message': f'Wrote {len(text)} characters{dest}.'}
