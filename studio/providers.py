
"""Provider metadata and OS-backed credentials are kept separate."""
import uuid
import hashlib
import re
import threading
import json
from pathlib import Path
from urllib.parse import urlsplit
from .credentials import Keychain
from .local_runtime import validate_runtime

class Profiles:
    def __init__(self,store,secrets=None):
        self.store=store;self.secrets=secrets if secrets is not None else Keychain()
        self.namespace=hashlib.sha256(str(Path(store.path).resolve()).encode()).hexdigest()[:24]
        self.lock=threading.RLock()
    def list(self):
        return [{k:v for k,v in p.items() if k not in ('has_key','credential_id','credential_namespace')}|{"key_present":bool(self._credential(p)),"revision":self.revision(p)} for p in self.store.setting("providers",[])]
    def revision(self,p):
        public_binding={key:p.get(key) for key in ('id','name','kind','base_url','model','local_runtime','web_search','credential_id','credential_namespace')}
        return hashlib.sha256(json.dumps(public_binding,sort_keys=True).encode()).hexdigest()
    def _credential(self,p):
        return p.get('credential_id') if p.get('has_key') and p.get('credential_namespace')==self.namespace else None
    def get(self,id):
        for p in self.store.setting("providers",[]):
            if p["id"]==id:return p
        raise ValueError("Подключение модели не найдено")
    def save(self,data):
        with self.lock:return self._save(data)
    def _save(self,data):
        if not isinstance(data,dict):raise ValueError("Неверный формат подключения")
        entries=self.store.setting("providers",[])
        id=data.get("id") or uuid.uuid4().hex
        if not isinstance(id,str) or not re.fullmatch('[0-9a-f]{32}',id):raise ValueError('Неверный идентификатор подключения')
        existing=next((p for p in entries if p["id"]==id),None)
        if data.get('id') and not existing:raise ValueError('Подключение не найдено; создайте новое без идентификатора')
        if not existing and len(entries)>=12:raise ValueError("Допустимо до 12 подключений")
        p={k:data.get(k,(existing or {}).get(k,"")) for k in ("name","base_url","model","kind","local_runtime","web_search")}
        if not all(isinstance(v,str) for v in p.values()) or p["kind"] not in ("local","cloud") or not p["name"].strip():
            raise ValueError("Укажите название и тип подключения")
        p={k:v.strip() for k,v in p.items()}
        if p['web_search'] not in ('','none','responses','anthropic') or p['kind']=='local' and p['web_search'] not in ('','none'):
            raise ValueError('Выберите облачное подключение Responses API или Claude API с интернет-поиском')
        validate_runtime({**p,'allow_external':p['kind']=='cloud'})
        if p['web_search']=='anthropic' and not p['base_url']:raise ValueError('Укажите адрес Claude API')
        if p["base_url"]:
            u=urlsplit(p["base_url"]);local=u.hostname in ("127.0.0.1","localhost","::1")
            if u.scheme not in ("http","https") or not u.hostname or u.username or u.password or u.query or u.fragment:
                raise ValueError("Неверный адрес API модели")
            if p["kind"]=="local" and not local:raise ValueError("Локальный профиль должен использовать loopback-адрес")
            if p["kind"]=="cloud" and (u.scheme!="https" or local):raise ValueError("Облачному профилю нужен внешний адрес HTTPS")
            if p['web_search']=='anthropic':
                if u.hostname!='api.anthropic.com' or u.port not in (None,443) or u.path.rstrip('/') not in ('','/v1','/v1/messages'):
                    raise ValueError('Родной Claude API использует официальный адрес https://api.anthropic.com/v1')
                p['base_url']='https://api.anthropic.com/v1'
        key=data.get("api_key","")
        if not isinstance(key,str) or len(key)>8192:raise ValueError("Неверный формат ключа")
        key=key.strip()
        if existing and existing.get('has_key') and p['base_url']!=existing['base_url'] and not key:
            raise ValueError('Перед сменой адреса удалите сохранённый ключ или введите новый ключ для нового адреса')
        if key and (not key.isascii() or any(ord(c)<33 for c in key)):raise ValueError("Ключ содержит недопустимые символы")
        old_credential=self._credential(existing or {})
        credential=old_credential
        if key:
            if not p["base_url"]:raise ValueError("Сначала укажите адрес API")
            credential=self.namespace+'-'+uuid.uuid4().hex
            self.secrets.set(credential,key)
        p.update(id=id,has_key=bool(credential),credential_id=credential,credential_namespace=self.namespace)
        entries=[e for e in entries if e["id"]!=id]+[p]
        self.store.set_setting("providers",entries)
        if key and old_credential:self.secrets.delete(old_credential)
        return next(e for e in self.list() if e["id"]==id)
    def remove_key(self,id):
        with self.lock:
            p=self.get(id);credential=self._credential(p)
            if credential:self.secrets.delete(credential)
            entries=self.store.setting("providers",[])
            for p in entries:
                if p["id"]==id:p.update(has_key=False,credential_id=None)
            self.store.set_setting("providers",entries)
    def config(self,id):
        p=self.get(id)
        return {"base_url":p["base_url"],"model":p["model"],"allow_external":p["kind"]=="cloud","key_env":"","local_runtime":p.get('local_runtime',''),"web_search":p.get('web_search','none')}
    def key(self,id):
        credential=self._credential(self.get(id))
        return self.secrets.get(credential) if credential else None
    def snapshot(self,id):
        with self.lock:
            p=self.get(id);credential=self._credential(p)
            key=self.secrets.get(credential) if credential else None
            if credential and key is None:raise ValueError('Ключ изменён или недоступен. Повторите запуск или сохраните его заново.')
            cfg={'base_url':p['base_url'],'model':p['model'],'allow_external':p['kind']=='cloud','key_env':'','local_runtime':p.get('local_runtime',''),'web_search':p.get('web_search','none'),'profile_revision':self.revision(p)}
            return cfg,key
    def delete(self,id):
        p=self.get(id)
        credential=self._credential(p)
        if credential:self.secrets.delete(credential)
        self.store.set_setting('providers',[p for p in self.store.setting('providers',[]) if p['id']!=id])
        roles=self.store.setting('roles',{})
        self.store.set_setting('roles',{role:pid for role,pid in roles.items() if pid!=id})

