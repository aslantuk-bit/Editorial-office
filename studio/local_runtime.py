
"""Opt-in lease through the user's existing guarded model launcher."""
import os
import queue
import subprocess
import sys
import threading
import json
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import build_opener,ProxyHandler,HTTPRedirectHandler

MODEL_IDS={'mtplx-flash-next-optimized-speed':'official','mtplx-flash-next-uncensored-optimized-speed':'uncensored'}
LAUNCHER=Path.home()/'.local/bin/flash-server'
READY='__EDITORIAL_MODEL_READY__'

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def verify_served_identity(cfg):
    try:
        opener=build_opener(ProxyHandler({}),NoRedirect())
        with opener.open(cfg['base_url'].rstrip('/')+'/models',timeout=8) as response:
            raw=response.read(65537)
        if len(raw)>65536:raise ValueError('Большой ответ списка моделей')
        data=json.loads(raw)
        ids={m.get('id') for m in data.get('data',[]) if isinstance(m,dict)}
        if cfg['model'] not in ids:raise ValueError('На порту запущена другая модель')
    except Exception as e:
        raise ValueError('Точный идентификатор запущенной Qwen не подтверждён. Исходные тексты не отправлялись.') from e

def validate_runtime(cfg):
    runtime=cfg.get('local_runtime','')
    if not runtime:return
    p=urlsplit(cfg.get('base_url',''))
    if runtime!='flash_next' or p.scheme!='http' or p.hostname!='127.0.0.1' or p.port!=8002 or p.path.rstrip('/')!='/v1' or cfg.get('model') not in MODEL_IDS or cfg.get('allow_external'):
        raise ValueError('Штатный запуск Flash-Next разрешён только для его локального API 127.0.0.1:8002/v1 и известной модели')

def check_dependencies(cfg):
    repo='NeosQ--Qwen3.8-Flash-Next-Uncensored-MTPLX-Optimized-Speed' if MODEL_IDS[cfg['model']]=='uncensored' else 'Youssofal--Qwen3.8-Flash-Next-MTPLX-Optimized-Speed'
    folder=Path.home()/'.mtplx/models'/repo
    index=folder/'model.safetensors.index.json'
    if not (folder/'config.json').is_file():raise ValueError('Локальные веса модели не найдены. Автоматическая загрузка отключена.')
    if index.is_file():
        names=set(json.loads(index.read_text()).get('weight_map',{}).values())
        complete=bool(names) and all(isinstance(name,str) and Path(name).name==name and (folder/name).is_file() and (folder/name).stat().st_size>0 for name in names)
    else:complete=(folder/'model.safetensors').is_file() and (folder/'model.safetensors').stat().st_size>0
    if not complete:raise ValueError('Полнота локальных весов не подтверждена. Новые файлы не скачиваются.')
    interpreters=list(Path('/opt/homebrew/var/mtplx').glob('venv-*/bin/python'))
    if not interpreters:raise ValueError('Установленное окружение MTPLX не найдено. Новые пакеты не устанавливаются.')
    for interpreter in interpreters:
        result=subprocess.run([str(interpreter),'-c','import llguidance'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
        if result.returncode:raise ValueError('Штатному MTPLX не хватает llguidance. Автоматическая установка отключена.')

class ModelLease:
    def __init__(self,cfg,progress=None):
        validate_runtime(cfg);self.cfg=cfg;self.proc=None;self.progress=progress
    def __enter__(self):
        if not self.cfg.get('local_runtime'):return self
        if not LAUNCHER.is_file():raise ValueError('Штатный flash-server не найден')
        check_dependencies(self.cfg)
        if self.progress:self.progress('model_starting','Штатный запуск локальной Qwen с защитой памяти')
        env={**os.environ,'FLASH_VARIANT':MODEL_IDS[self.cfg['model']]}
        command=[str(LAUNCHER),'run',sys.executable,'-u','-c',"import sys; print('"+READY+"', flush=True); sys.stdin.read()"]
        self.proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1,env=env)
        lines=queue.Queue()
        def drain():
            try:
                for line in self.proc.stdout:lines.put(line.strip())
            finally:lines.put(None)
        threading.Thread(target=drain,daemon=True).start()
        import time
        deadline=time.monotonic()+650
        try:
            while True:
                remaining=deadline-time.monotonic()
                if remaining<=0:raise ValueError('Штатный запуск модели не завершился за отведённое время')
                try:line=lines.get(timeout=remaining)
                except queue.Empty:raise ValueError('Истёк срок запуска локальной модели')
                if line==READY:
                    verify_served_identity(self.cfg)
                    return self
                if line is None:raise ValueError('Штатный запуск Qwen отменён: проверьте доступную память, занятость моделей и журнал flash-server. Ограничения не обходились.')
        except BaseException:
            self.__exit__(None,None,None);raise
    def __exit__(self,*args):
        if self.proc:
            try:self.proc.stdin.close()
            except (OSError,ValueError):pass
            try:self.proc.wait(timeout=25)
            except subprocess.TimeoutExpired:
                # The installed wrapper owns startup and cleanup. EOF releases its
                # client once ready; killing it here could strand a disowned engine.
                proc=self.proc
                def reap():
                    try:proc.wait()
                    finally:
                        if proc.stdout:proc.stdout.close()
                threading.Thread(target=reap,daemon=True).start()
            else:
                if self.proc.stdout:self.proc.stdout.close()
        return False

