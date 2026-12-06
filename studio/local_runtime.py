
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
# oMLX с Qwen4-35B-A3B (с 06.12.2026 основная локальная модель вместо Flash-Next): порт 8004, omlx-server.
OMLX_MODELS={'Qwen4-35B-A3B-oQ8e-mtp','Qwen4-35B-A3B-Uncensored-oQ8e-mtp'}
OMLX_LAUNCHER=Path.home()/'.local/bin/omlx-server'
RUNTIMES={'flash_next':{'port':8002,'models':set(MODEL_IDS),'launcher':LAUNCHER,'title':'Flash-Next'},
          'omlx':{'port':8004,'models':OMLX_MODELS,'launcher':OMLX_LAUNCHER,'title':'oMLX (Qwen4)'}}
def launcher_for(runtime):return LAUNCHER if runtime=='flash_next' else OMLX_LAUNCHER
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

def already_serving(cfg):
    """Фоновая работа (перевод заголовков, отбор тем) берёт Flash-Next, только если его уже держит другая
    работа: ради неё 83 ГБ не загружаются (решение пользователя 02.12.2026). Не локальная модель — можно."""
    runtime=cfg.get('local_runtime')
    if runtime not in RUNTIMES:return True
    if runtime=='omlx':return omlx_loaded(cfg)
    try:verify_served_identity(cfg)
    except ValueError:return False
    return True

def omlx_loaded(cfg):
    """oMLX перечисляет в /v1/models и незагруженные модели: смотрим, загружена ли нужная."""
    try:
        opener=build_opener(ProxyHandler({}),NoRedirect())
        with opener.open(cfg['base_url'].rstrip('/')+'/models/status',timeout=8) as response:
            raw=response.read(1_000_001)
        models=json.loads(raw).get('models',[])
        return any(isinstance(m,dict) and m.get('id')==cfg.get('model') and m.get('loaded') for m in models)
    except Exception:
        return False

def validate_runtime(cfg):
    runtime=cfg.get('local_runtime','')
    if not runtime:return
    p=urlsplit(cfg.get('base_url',''))
    spec=RUNTIMES.get(runtime)
    if not spec or p.scheme!='http' or p.hostname!='127.0.0.1' or p.port!=spec['port'] or p.path.rstrip('/')!='/v1' or cfg.get('model') not in spec['models'] or cfg.get('allow_external'):
        raise ValueError('Штатный запуск локальной модели разрешён только для Flash-Next (127.0.0.1:8002/v1) или oMLX (127.0.0.1:8004/v1) и известной модели')

def check_dependencies(cfg):
    if cfg.get('local_runtime')=='omlx':
        folder=Path.home()/'omlx-models'/cfg['model']
        index=folder/'model.safetensors.index.json'
        if not (folder/'config.json').is_file() or not index.is_file():raise ValueError('Локальные веса модели oMLX не найдены. Автоматическая загрузка отключена.')
        names=set(json.loads(index.read_text()).get('weight_map',{}).values())
        if not names or not all(isinstance(n,str) and Path(n).name==n and (folder/n).is_file() and (folder/n).stat().st_size>0 for n in names):
            raise ValueError('Полнота локальных весов не подтверждена. Новые файлы не скачиваются.')
        if not (Path.home()/'omlx/.venv/bin/omlx').is_file():raise ValueError('Установленный oMLX не найден. Новые пакеты не устанавливаются.')
        return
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
        runtime=self.cfg['local_runtime'];launcher=launcher_for(runtime)
        if not launcher.is_file():raise ValueError('Штатный '+launcher.name+' не найден')
        check_dependencies(self.cfg)
        if self.progress:self.progress('model_starting','Штатный запуск локальной Qwen с защитой памяти')
        env={**os.environ}
        if runtime=='flash_next':env['FLASH_VARIANT']=MODEL_IDS[self.cfg['model']]
        command=[str(launcher),'run',sys.executable,'-u','-c',"import sys; print('"+READY+"', flush=True); sys.stdin.read()"]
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
                if line is None:raise ValueError('Штатный запуск Qwen отменён: проверьте доступную память, занятость моделей и журнал flash-server или omlx-server. Ограничения не обходились.')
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

