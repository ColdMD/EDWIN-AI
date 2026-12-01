"""Optional offline Wav2Lip batch renderer.

Wav2Lip outputs an MP4 AFTER an inference job. It is not low-latency live
animation on ordinary CPUs. The EDWIN original face retains existing live
waveform lip sync; the rendered video can optionally be previewed separately.
"""
from __future__ import annotations
import os
import subprocess
import sys
import tempfile
from pathlib import Path

class LipSyncError(RuntimeError): pass

def configured()->bool:
 repo=Path(os.environ.get('EDWIN_WAV2LIP_REPO',''))
 checkpoint=Path(os.environ.get('EDWIN_WAV2LIP_CHECKPOINT',''))
 face=Path(os.environ.get('EDWIN_WAV2LIP_FACE',''))
 return (repo/'inference.py').is_file() and checkpoint.is_file() and face.is_file()

def render(audio:Path,output:Path)->Path:
 if not configured():raise LipSyncError('Set EDWIN_WAV2LIP_REPO, EDWIN_WAV2LIP_CHECKPOINT, and EDWIN_WAV2LIP_FACE')
 repo=Path(os.environ['EDWIN_WAV2LIP_REPO']).resolve()
 checkpoint=Path(os.environ['EDWIN_WAV2LIP_CHECKPOINT']).resolve()
 face=Path(os.environ['EDWIN_WAV2LIP_FACE']).resolve()
 if audio.stat().st_size>25_000_000:raise LipSyncError('Audio exceeds 25 MB')
 if face.suffix.lower() not in ('.jpg','.jpeg','.png','.mp4','.avi'):
  raise LipSyncError('Face input must be a photo or video')
 output.parent.mkdir(exist_ok=True,parents=True)
 cmd=[sys.executable,str(repo/'inference.py'),'--checkpoint_path',str(checkpoint),'--face',str(face),
      '--audio',str(audio),'--outfile',str(output),'--pads','0','10','0','0']
 try:result=subprocess.run(cmd,cwd=repo,timeout=600,capture_output=True,text=True)
 except (OSError,subprocess.TimeoutExpired) as exc:raise LipSyncError('Wav2Lip processing failed: '+str(exc)[:200]) from exc
 if result.returncode or not output.is_file():
  raise LipSyncError('Wav2Lip failed: '+result.stderr[-600:])
 return output
