"""Recursive archiver with manifests, SHA-256, JSONL logs and optional AES-256.

EDW is an EDWIN-specific authenticated encryption wrapper around a standard ZIP:
magic (8 bytes) + salt (16 bytes) + nonce (12 bytes) + ciphertext + GCM tag (16 bytes).
It is NOT a standard AES ZIP. Standard AES ZIP requires the optional pyzipper package.
"""
from __future__ import annotations
import datetime as dt
import getpass
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

MAGIC=b'EDWINA01'
CHUNK=1024*1024

class ArchiveError(RuntimeError): pass

class EventLogger:
    def __init__(self, path:Path):
        self.path=path
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self._lock=threading.Lock()
    def emit(self, level, event, **fields):
        item={'time_utc':dt.datetime.now(dt.timezone.utc).isoformat(), 'level':level,'event':event, **fields}
        with self._lock:
            with self.path.open('a',encoding='utf8') as f:
                f.write(json.dumps(item,ensure_ascii=False,default=str)+'\n')


def sha256(path:Path)->str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda:f.read(CHUNK),b''): h.update(part)
    return h.hexdigest()


def files_for(root:Path, excluded:Path|None=None):
    """Do not follow symlinks, omit the output archive and manifest from the input."""
    root=root.resolve(strict=True)
    if not root.is_dir(): raise ArchiveError('Input must be an existing folder')
    for path in sorted(root.rglob('*')):
        if path.is_symlink(): continue
        if path.is_file() and (excluded is None or path.resolve()!=excluded.resolve()):
            yield path


def _manifest(root:Path, files:list[Path], threads:int, log:EventLogger):
    result=[]
    def one(p):
        return {'path':p.relative_to(root).as_posix(),'bytes':p.stat().st_size,'sha256':sha256(p)}
    with ThreadPoolExecutor(max_workers=threads) as executor:
        futures={executor.submit(one,p):p for p in files}
        for future in as_completed(futures):
            try:
                record=future.result();result.append(record)
                log.emit('INFO','file_hashed',**record)
            except Exception as exc:
                log.emit('ERROR','file_failed',file=str(futures[future]),error=str(exc))
                raise ArchiveError('Failed reading '+str(futures[future])) from exc
    return sorted(result,key=lambda x:x['path'])


def _aes_encrypt(plain:Path,output:Path,password:str,log:EventLogger):
    from cryptography.hazmat.primitives.ciphers import Cipher,algorithms,modes
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    salt=os.urandom(16); nonce=os.urandom(12)
    key=Scrypt(salt=salt,length=32,n=2**15,r=8,p=1).derive(password.encode('utf8'))
    encryptor=Cipher(algorithms.AES(key),modes.GCM(nonce)).encryptor()
    with plain.open('rb') as source,output.open('wb') as dest:
        dest.write(MAGIC+salt+nonce)
        while block:=source.read(CHUNK): dest.write(encryptor.update(block))
        dest.write(encryptor.finalize());dest.write(encryptor.tag)
    log.emit('INFO','encrypted_aes256_gcm',output=str(output))


def decrypt_edw(source:Path,output:Path,password:str):
    """Authenticated streaming decryption. Wrong password leaves no output."""
    from cryptography.hazmat.primitives.ciphers import Cipher,algorithms,modes
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    from cryptography.exceptions import InvalidTag
    source=Path(source).expanduser().resolve()
    output=Path(output).expanduser().resolve()
    if not password: raise ArchiveError('Password required')
    if source==output: raise ArchiveError('Decryption output must differ from the encrypted archive')
    if output.exists(): raise ArchiveError('Decryption output already exists; choose a new path')
    with source.open('rb') as f:
        head=f.read(36)
        if len(head)!=36 or head[:8]!=MAGIC: raise ArchiveError('Not an EDWIN AES archive')
        salt,nonce=head[8:24],head[24:36]
        size=source.stat().st_size
        if size<52:raise ArchiveError('Archive is truncated')
        f.seek(-16,2);tag=f.read(16);f.seek(36)
        remain=size-36-16
        key=Scrypt(salt=salt,length=32,n=2**15,r=8,p=1).derive(password.encode('utf8'))
        dec=Cipher(algorithms.AES(key),modes.GCM(nonce,tag)).decryptor()
        temp=output.with_name(output.name+'.partial')
        try:
            with temp.open('wb') as target:
                while remain:
                    chunk=f.read(min(CHUNK,remain))
                    if not chunk:raise ArchiveError('Archive is truncated')
                    remain-=len(chunk);target.write(dec.update(chunk))
                target.write(dec.finalize())
            temp.replace(output)
        except (InvalidTag,ValueError) as exc:
            temp.unlink(missing_ok=True)
            raise ArchiveError('Wrong password or modified archive (authentication failed)') from exc
        except Exception:
            temp.unlink(missing_ok=True);raise
    return output


def _find_7z():
    for name in ('7z','7zz','7za','7z.exe'):
        found=shutil.which(name)
        if found:return found
    candidate=Path(os.getenv('ProgramFiles',''))/'7-Zip'/'7z.exe'
    return str(candidate) if candidate.is_file() else None


def create_archive(folder:Path,output:Path,*,fmt:str='zip',password:str|None=None,threads:int=4,
                   level:int=6, allow_password_argv:bool=False):
    """Create recursive archives. SFX needs external 7-Zip, executable is not silently run."""
    root=Path(folder).expanduser().resolve(strict=True)
    output=Path(output).expanduser().resolve()
    if not root.is_dir():raise ArchiveError('Folder does not exist')
    if fmt not in ('zip','edw','aeszip','7z','sfx'): raise ArchiveError('Format must be zip, edw, aeszip, 7z or sfx')
    if threads<1 or threads>32:raise ArchiveError('Threads must be 1..32')
    if level<0 or level>9:raise ArchiveError('Compression level must be 0..9')
    if fmt in ('edw','aeszip') and not password:raise ArchiveError('Encryption requires a nonempty password')
    if fmt=='zip' and password:raise ArchiveError('Use --format aeszip or edw for password protection')
    if output.is_relative_to(root):raise ArchiveError('Save the archive outside its source folder to prevent recursion')
    sidecars=[Path(str(output)+suffix) for suffix in ('.sha256','.manifest.json','.log.jsonl')]
    if output.exists() or any(path.exists() for path in sidecars):
        raise ArchiveError('Output archive or sidecar already exists; choose a new path')
    output.parent.mkdir(parents=True,exist_ok=True)
    log=EventLogger(Path(str(output)+'.log.jsonl'))
    stamp=dt.datetime.now(dt.timezone.utc).isoformat()
    log.emit('INFO','start',created_utc=stamp,folder=str(root),format=fmt,threads=threads,encrypted=bool(password))
    start=time.monotonic()
    try:
        files=list(files_for(root));manifest=_manifest(root,files,threads,log)
        package_meta={'created_utc':stamp,'source_folder':root.name,'format':fmt,'entries':manifest,
                      'file_count':len(manifest),'total_input_bytes':sum(x['bytes'] for x in manifest)}
        if fmt in ('zip','edw','aeszip'):
            with tempfile.TemporaryDirectory(prefix='edwin-archive-') as temp_dir:
                raw=Path(temp_dir)/'payload.zip'
                destination=raw if fmt=='edw' else output
                if fmt=='aeszip':
                    try:import pyzipper
                    except ImportError as exc:raise ArchiveError('AES ZIP requires optional dependency: pip install pyzipper') from exc
                    with pyzipper.AESZipFile(destination,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=level,encryption=pyzipper.WZ_AES) as z:
                        z.setpassword(password.encode('utf8'));z.setencryption(pyzipper.WZ_AES,nbits=256)
                        for f in files:
                            z.write(f,f.relative_to(root).as_posix());log.emit('INFO','file_added',file=str(f.relative_to(root)))
                        z.writestr('EDWIN_MANIFEST.json',json.dumps(package_meta,indent=2))
                else:
                    with zipfile.ZipFile(destination,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=level,allowZip64=True) as z:
                        for f in files:
                            z.write(f,f.relative_to(root).as_posix());log.emit('INFO','file_added',file=str(f.relative_to(root)))
                        z.writestr('EDWIN_MANIFEST.json',json.dumps(package_meta,indent=2))
                if fmt=='edw':_aes_encrypt(raw,output,password,log)
        else:
            seven=_find_7z()
            if not seven:raise ArchiveError('7-Zip executable required for 7z/SFX. Install 7-Zip and add it to PATH.')
            if fmt=='sfx' and os.name!='nt':raise ArchiveError('Windows SFX creation requires Windows 7-Zip')
            if password and not allow_password_argv:
                raise ArchiveError('7-Zip would expose the password in process arguments; use EDW/AESZIP, or opt in with --allow-password-argv')
            opts=[seven,'a','-y',f'-mx={level}',f'-mmt={threads}']
            if fmt=='7z':opts+=['-t7z']
            if fmt=='sfx':opts+=['-t7z','-sfx']
            if password:opts+=['-p'+password,'-mhe=on']
            opts+=[str(output),root.name]
            proc=subprocess.run(opts,cwd=root.parent,text=True,capture_output=True,timeout=3600)
            for line in (proc.stdout+'\n'+proc.stderr).splitlines():
                if line.strip():log.emit('INFO' if proc.returncode==0 else 'ERROR','7z_output',text=line[:500])
            if proc.returncode:raise ArchiveError('7-Zip exited with code '+str(proc.returncode)+'; inspect the JSONL log')
        package_meta['archive_bytes']=output.stat().st_size
        package_meta['archive_sha256']=sha256(output)
        package_meta['elapsed_seconds']=round(time.monotonic()-start,3)
        Path(str(output)+'.sha256').write_text(package_meta['archive_sha256']+'  '+output.name+'\n',encoding='ascii')
        Path(str(output)+'.manifest.json').write_text(json.dumps(package_meta,indent=2),encoding='utf8')
        log.emit('INFO','completed',sha256=package_meta['archive_sha256'],bytes=package_meta['archive_bytes'],elapsed_seconds=package_meta['elapsed_seconds'])
        return package_meta
    except Exception as exc:
        log.emit('ERROR','failed',error=str(exc))
        output.unlink(missing_ok=True)
        raise


def verify_archive(archive:Path,expected:str|None=None):
    archive=Path(archive)
    if expected is None:
        sha_file=Path(str(archive)+'.sha256')
        if not sha_file.is_file():raise ArchiveError('Checksum file not found: '+str(sha_file))
        expected=sha_file.read_text(encoding='ascii').split()[0]
    actual=sha256(archive)
    return {'ok':actual.lower()==expected.lower(),'expected_sha256':expected.lower(),
            'actual_sha256':actual,'archive':str(archive)}
