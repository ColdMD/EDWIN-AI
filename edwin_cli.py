"""EDWIN command-line utilities. python edwin_cli.py --help"""
from __future__ import annotations
import argparse
import getpass
import json
import os
import sys
from pathlib import Path
from backend.archive_tools import create_archive,verify_archive,decrypt_edw,ArchiveError
from backend.memory_store import MemoryStore


def build_parser():
 p=argparse.ArgumentParser(prog='edwin',description='EDWIN local desktop assistant: archives, memory and optional AI modules')
 sub=p.add_subparsers(dest='command',required=True)
 a=sub.add_parser('archive',help='Create, decrypt, verify and checksum archives')
 aa=a.add_subparsers(dest='action',required=True)
 create=aa.add_parser('create',help='Recursively compress folder with optional AES-256')
 create.add_argument('folder',type=Path);create.add_argument('output',type=Path)
 create.add_argument('--format',choices=['zip','edw','aeszip','7z','sfx'],default='zip')
 create.add_argument('--password-env',metavar='NAME',help='Read password from environment variable (not argv)')
 create.add_argument('--ask-password',action='store_true',help='Prompt securely for password')
 create.add_argument('--threads',type=int,default=4,help='Concurrent checksumming workers / 7-Zip threads')
 create.add_argument('--level',type=int,default=6)
 create.add_argument('--allow-password-argv',action='store_true',help='For external 7-Zip only: exposes password in process arguments')
 check=aa.add_parser('verify',help='Compare archive against .sha256 sidecar')
 check.add_argument('archive',type=Path);check.add_argument('--sha256')
 decrypt=aa.add_parser('decrypt',help='Decrypt an EDW AES-256-GCM archive to a ZIP')
 decrypt.add_argument('archive',type=Path);decrypt.add_argument('output',type=Path)
 decrypt.add_argument('--password-env');decrypt.add_argument('--ask-password',action='store_true')
 mem=sub.add_parser('memory',help='Local SQLite context retrieval')
 mm=mem.add_subparsers(dest='action',required=True)
 add=mm.add_parser('add');add.add_argument('text')
 search=mm.add_parser('search');search.add_argument('query');search.add_argument('--limit',type=int,default=10)
 listing=mm.add_parser('list');listing.add_argument('--limit',type=int,default=20)
 delete=mm.add_parser('delete');delete.add_argument('id',type=int)
 bio=sub.add_parser('biometric',help='Optional camera enrollment/verification (not spoof-proof)')
 bb=bio.add_subparsers(dest='action',required=True);bb.add_parser('enroll');bb.add_parser('verify');bb.add_parser('status')
 sp=sub.add_parser('speech',help='Local ASR/TTS optional tools')
 ss=sp.add_subparsers(dest='action',required=True)
 st=ss.add_parser('transcribe');st.add_argument('audio',type=Path);st.add_argument('--model',default='tiny');st.add_argument('--language')
 vo=ss.add_parser('synthesize');vo.add_argument('text');vo.add_argument('output',type=Path);vo.add_argument('--model',type=Path)
 lip=sub.add_parser('lipsync',help='Optional Wav2Lip render (offline batch, not live)')
 ll=lip.add_subparsers(dest='action',required=True);lr=ll.add_parser('render');lr.add_argument('audio',type=Path);lr.add_argument('output',type=Path)
 return p


def password_for(args):
 env=getattr(args,'password_env',None);ask=getattr(args,'ask_password',False)
 if env and ask:raise ValueError('Use --password-env or --ask-password, not both')
 if env:return os.environ.get(env) or (_ for _ in ()).throw(ValueError('Missing or empty password environment variable '+env))
 if ask:return getpass.getpass('Archive password: ')
 return None


def main(argv=None):
 args=build_parser().parse_args(argv)
 try:
  if args.command=='archive':
   if args.action=='create':
    p=password_for(args)
    result=create_archive(args.folder,args.output,fmt=args.format,password=p,threads=args.threads,level=args.level,
                          allow_password_argv=args.allow_password_argv)
   elif args.action=='decrypt':
    p=password_for(args)
    if not p:raise ValueError('Decryption needs --ask-password or --password-env')
    output=decrypt_edw(args.archive,args.output,p);result={'decrypted':str(output)}
   else:
    result=verify_archive(args.archive,args.sha256)
    print(json.dumps(result,indent=2));return 0 if result['ok'] else 2
  elif args.command=='memory':
   store=MemoryStore(Path(os.getenv('EDWIN_DATA_DIR',Path.home()/'.edwin-assistant'))/'memory.sqlite3')
   if args.action=='add':result={'id':store.add(args.text)}
   elif args.action=='search':result={'matches':store.search(args.query,args.limit)}
   elif args.action=='list':result={'notes':store.list(args.limit)}
   elif args.action=='delete':result={'deleted':store.delete(args.id)}
  elif args.command=='biometric':
   from backend.biometrics import enroll,verify,template_path
   if args.action=='enroll':result=enroll()
   elif args.action=='verify':result={'matched':verify()}
   else:result={'enrolled':template_path().is_file(),'required_on_approval':os.getenv('EDWIN_REQUIRE_FACE','0')=='1'}
  elif args.command=='speech':
   from backend.speech_engine import transcribe_audio,piper_audio
   if args.action=='transcribe':result=transcribe_audio(args.audio,model=args.model,language=args.language)
   else:
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_bytes(piper_audio(args.text,args.model));result={'saved':str(args.output)}
  elif args.command=='lipsync':
   from backend.neural_lipsync import render
   result={'video':str(render(args.audio,args.output))}
  print(json.dumps(result,indent=2,ensure_ascii=False));return 0
 except Exception as exc:
  print('EDWIN ERROR: '+str(exc),file=sys.stderr);return 1

if __name__=='__main__':raise SystemExit(main())
