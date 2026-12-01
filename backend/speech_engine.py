"""Optional local Faster-Whisper speech recognition and Piper neural TTS.
Models are never bundled; the user installs/downloads them explicitly.
"""
from __future__ import annotations
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import wave
from functools import lru_cache
from pathlib import Path

class SpeechError(RuntimeError):pass

@lru_cache(maxsize=2)
def _whisper_model(name:str):
 try:from faster_whisper import WhisperModel
 except ImportError as exc:raise SpeechError('Install optional speech dependencies: pip install faster-whisper') from exc
 return WhisperModel(name,device='cpu',compute_type='int8',cpu_threads=max(1,min(6,os.cpu_count() or 2)))

def _ensure_pcm_wav(audio_path:Path,temp_dir:Path)->Path:
 if audio_path.suffix.lower()=='.wav':
  try:
   with wave.open(str(audio_path),'rb') as w:
    if w.getcomptype()=='NONE' and w.getsampwidth()==2:
     return audio_path
  except wave.Error:
   pass
 ffmpeg=shutil.which('ffmpeg')
 if not ffmpeg:
  raise SpeechError('ffmpeg is required to convert non-WAV recordings. Record PCM WAV or install ffmpeg.')
 wav_path=temp_dir/'converted.wav'
 proc=subprocess.run([ffmpeg,'-y','-i',str(audio_path),'-ar','16000','-ac','1','-sample_fmt','s16',str(wav_path)],
  capture_output=True,text=True,timeout=30)
 if proc.returncode!=0 or not wav_path.is_file():
  raise SpeechError('Could not decode audio recording: '+(proc.stderr or '')[-200:])
 return wav_path

def _windows_sapi_transcribe(wav_path:Path,language:str)->str:
 if os.name!='nt':
  raise SpeechError('Offline Windows speech recognition is only available on Windows')
 culture='en-GB' if language.lower().startswith('en-gb') else 'en-US'
 script="""Add-Type -AssemblyName System.Speech
$culture = [System.Globalization.CultureInfo]::GetCultureInfo($env:EDWIN_SR_LANG)
try { $engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine($culture) }
catch { $engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine }
$engine.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$engine.SetInputToWaveFile($env:EDWIN_WAV_PATH)
$parts = @()
try { while ($null -ne ($res = $engine.Recognize())) { if ($res.Text) { $parts += $res.Text } } } catch {}
$engine.Dispose()
Write-Output ($parts -join ' ')"""
 proc=subprocess.run(['powershell','-NoProfile','-Command',script],
  env={**os.environ,'EDWIN_WAV_PATH':str(wav_path),'EDWIN_SR_LANG':culture},
  capture_output=True,text=True,timeout=25)
 if proc.returncode!=0:
  raise SpeechError('Offline speech recognition failed: '+(proc.stderr or '')[-200:])
 return proc.stdout.strip()

def transcribe_audio(audio_path:Path,*,model='tiny',language:str|None=None)->dict:
 if model not in ('tiny','base','small','medium'):
  raise SpeechError('Choose a supported Whisper model: tiny, base, small, medium')
 if audio_path.stat().st_size>25_000_000:raise SpeechError('Audio limit: 25 MB')
 if importlib.util.find_spec('faster_whisper') is not None:
  segments,info=_whisper_model(model).transcribe(str(audio_path),language=language,beam_size=3,vad_filter=True)
  result=[{'start':round(s.start,2),'end':round(s.end,2),'text':s.text} for s in segments]
  return {'text':' '.join(s['text'].strip() for s in result).strip(),'language':info.language,'segments':result}
 lang=language or 'en-GB'
 with tempfile.TemporaryDirectory(prefix='edwin-sr-') as temp:
  wav_path=_ensure_pcm_wav(audio_path,Path(temp))
  try:
   import speech_recognition as sr
   recognizer=sr.Recognizer()
   with sr.AudioFile(str(wav_path)) as source:
    audio_data=recognizer.record(source)
   try:
    text=recognizer.recognize_google(audio_data,language=lang)
    return {'text':text.strip(),'language':lang,'segments':[],'engine':'google'}
   except sr.UnknownValueError:
    return {'text':'','language':lang,'segments':[],'engine':'google'}
   except sr.RequestError as exc:
    if os.name=='nt' and lang.lower().startswith('en'):
     return {'text':_windows_sapi_transcribe(wav_path,lang),'language':lang,'segments':[],'engine':'windows'}
    raise SpeechError('Speech recognition service unreachable: '+str(exc)[:180]) from exc
  except ImportError as exc:
   if os.name=='nt' and lang.lower().startswith('en'):
    return {'text':_windows_sapi_transcribe(wav_path,lang),'language':lang,'segments':[],'engine':'windows'}
   raise SpeechError('Install SpeechRecognition or faster-whisper to transcribe audio.') from exc

def piper_audio(text:str,model_path:Path|None=None)->bytes:
 binary=os.environ.get('EDWIN_PIPER_BINARY') or shutil.which('piper')
 model=Path(model_path or os.environ.get('EDWIN_PIPER_MODEL',''))
 if not binary:raise SpeechError('Piper binary is not installed. Set EDWIN_PIPER_BINARY or add piper to PATH.')
 if not model.is_file() or model.suffix!='.onnx':raise SpeechError('Set EDWIN_PIPER_MODEL to a downloaded .onnx voice model file')
 if not text.strip() or len(text)>4000:raise SpeechError('Speech text must contain 1..4000 characters')
 with tempfile.TemporaryDirectory() as temp:
  output=Path(temp)/'speech.wav'
  cmd=[str(binary),'--model',str(model),'--output_file',str(output)]
  try:proc=subprocess.run(cmd,input=text,text=True,capture_output=True,timeout=150)
  except (OSError,subprocess.TimeoutExpired) as exc:raise SpeechError('Piper execution failed: '+str(exc)[:200]) from exc
  if proc.returncode or not output.is_file():raise SpeechError('Piper failed: '+proc.stderr[-300:])
  return output.read_bytes()

async def edge_neural_audio(text:str,*,voice:str='en-GB-RyanNeural',rate:str='+0%',pitch:str='+0Hz')->bytes:
 """Synthesize natural neural speech via Microsoft Edge TTS without API keys."""
 try:import edge_tts
 except ImportError as exc:raise SpeechError('Install edge-tts to use natural neural voices: pip install edge-tts') from exc
 clean=text.strip()
 if not clean or len(clean)>4000:raise SpeechError('Speech text must contain 1..4000 characters')
 if not re.fullmatch(r'[a-z]{2,3}-[A-Z]{2}-[A-Za-z0-9]+Neural',voice):
  raise SpeechError('Unsupported neural voice identifier')
 if not re.fullmatch(r'[+-]\d{1,3}%',rate) or not -50<=int(rate[:-1])<=100:
  raise SpeechError('Invalid neural speech rate')
 if not re.fullmatch(r'[+-]\d{1,3}Hz',pitch) or not -50<=int(pitch[:-2])<=50:
  raise SpeechError('Invalid neural speech pitch')
 audio=bytearray()
 try:
  comm=edge_tts.Communicate(clean,voice,rate=rate,pitch=pitch)
  async for chunk in comm.stream():
   if chunk.get('type')=='audio' and chunk.get('data'):
    audio.extend(chunk['data'])
 except Exception as exc:
  raise SpeechError('Neural voice synthesis failed: '+str(exc)[:200]) from exc
 if len(audio)<40:raise SpeechError('Neural voice service returned no audio')
 return bytes(audio)
