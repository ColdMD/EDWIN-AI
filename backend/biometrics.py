"""Opt-in, local OpenCV LBPH facial *convenience* verification.

Does not provide robust liveness and MUST NOT be the sole authentication layer.
Frames remain in RAM; only the trained LBPH template is stored locally.
Requires opencv-contrib-python (cv2.face) and a working webcam.
"""
from __future__ import annotations
import os
import time
from pathlib import Path

class BiometricError(RuntimeError):pass

def _cv():
 try:import cv2
 except ImportError as exc:raise BiometricError('Install opencv-contrib-python') from exc
 if not hasattr(cv2,'face') or not hasattr(cv2.face,'LBPHFaceRecognizer_create'):
  raise BiometricError('OpenCV LBPH requires: pip install opencv-contrib-python')
 return cv2

def template_path()->Path:
 base=Path(os.environ.get('EDWIN_DATA_DIR',Path.home()/'.edwin-assistant'))
 base.mkdir(parents=True,exist_ok=True)
 return base/'face_template.yml'

def _capture(samples:int,seconds:float):
 cv2=_cv()
 cascade=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
 if cascade.empty():raise BiometricError('OpenCV face detector unavailable')
 cam=cv2.VideoCapture(0,cv2.CAP_DSHOW if os.name=='nt' else cv2.CAP_ANY)
 if not cam.isOpened():raise BiometricError('Cannot open webcam. Check permissions and whether another app uses it.')
 result=[];start=time.monotonic();last=0
 try:
  while time.monotonic()-start<seconds and len(result)<samples:
   ok,frame=cam.read()
   if not ok:continue
   gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
   faces=cascade.detectMultiScale(gray,scaleFactor=1.12,minNeighbors=5,minSize=(85,85))
   if len(faces)!=1 or time.monotonic()-last<.20:continue
   x,y,w,h=map(int,faces[0]);roi=gray[y:y+h,x:x+w]
   roi=cv2.equalizeHist(cv2.resize(roi,(160,160)))
   result.append(roi);last=time.monotonic()
 finally:cam.release()
 return result

def enroll()->dict:
 cv2=_cv();faces=_capture(20,25)
 if len(faces)<12:raise BiometricError('Enrollment needs at least 12 clear, single-face frames in good light')
 import numpy as np
 detector=cv2.face.LBPHFaceRecognizer_create(radius=1,neighbors=8,grid_x=8,grid_y=8)
 detector.train(faces,np.ones(len(faces),dtype=np.int32))
 path=template_path();detector.write(str(path))
 try:os.chmod(path,0o600)
 except OSError:pass
 return {'enrolled':True,'frames':len(faces),'template_path':str(path)}

def verify()->bool:
 cv2=_cv();path=template_path()
 if not path.is_file():raise BiometricError('No enrolled face template. Run python edwin_cli.py biometric enroll')
 detector=cv2.face.LBPHFaceRecognizer_create();detector.read(str(path))
 faces=_capture(7,15)
 if len(faces)<4:return False
 guesses=[detector.predict(f) for f in faces]
 # LBPH distance is environment dependent. Conservative threshold but spoofable.
 return sum(label==1 and score<62 for label,score in guesses)>=4

def enabled()->bool:
 return os.environ.get('EDWIN_REQUIRE_FACE','').strip().lower() in ('1','true','yes')
