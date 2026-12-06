
"""Small configurable chat-completions adapter. No tool execution or implicit providers."""
import json
import os
import http.client
from .network import request_deadline
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler, HTTPSHandler
from .tls import tls_context

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

class ModelError(ValueError):
    """Safe operational diagnostic without provider bodies or credentials.

    model_output may carry the assistant text for a local diagnostics file;
    it is never part of str(error)."""
    model_output=None

class Model:
    def __init__(self,config,key_loader=None):
        self.config=config
        self.key_loader=key_loader
        self.last_usage=None
        self.call_count=0
        url=config.get("base_url","")
        if not url: raise ValueError("Укажите адрес API модели в настройках")
        p=urlsplit(url)
        local=p.hostname in ("127.0.0.1","localhost","::1")
        if not local and not config.get("allow_external"):
            raise ValueError("Внешняя модель не разрешена в настройках")
        if p.scheme not in ("http","https") or p.username or p.password or not p.hostname or p.query or p.fragment:
            raise ValueError("Укажите корректный адрес API модели")
        if not local and p.scheme!="https": raise ValueError("Для внешней модели нужен HTTPS")
        if not config.get("model"): raise ValueError("Укажите точный идентификатор модели в настройках")
        self.url=url.rstrip("/")+"/chat/completions"
    def complete(self,messages,schema=None):
        request_data={"model":self.config["model"],"messages":messages,
                      "temperature":0.2,"max_tokens":self.config.get('max_tokens',8192),"stream":False}
        if self.config.get('local_runtime') in ('flash_next','omlx'):
            # This editorial extraction request must leave its budget for the
            # three language versions. Other agents keep their own settings.
            request_data['chat_template_kwargs']={'enable_thinking':False}
        payload=json.dumps(request_data,ensure_ascii=False).encode()
        headers={"Content-Type":"application/json"}
        key=self.key_loader() if self.key_loader else os.environ.get(self.config.get("key_env","EDITORIAL_MODEL_KEY"),"")
        if key: headers["Authorization"]="Bearer "+key
        p=urlsplit(self.url)
        connection=(http.client.HTTPSConnection(p.hostname,p.port,timeout=180,context=tls_context()) if p.scheme=='https' else http.client.HTTPConnection(p.hostname,p.port,timeout=180))
        try:
            self.call_count+=1
            with request_deadline(connection,180) as attach:
                connection.request('POST',p.path or '/',body=payload,headers=headers)
                response=connection.getresponse();attach(response)
                if response.status!=200:
                    hint={401:'ключ не принят сервером',403:'нет разрешения на модель',404:'проверьте адрес API и идентификатор модели',429:'достигнут лимит запросов или квоты',503:'модель занята или недоступна'}.get(response.status,'ошибка сервера модели')
                    raise ModelError('HTTP '+str(response.status)+': '+hint+'. Ваш текст сохранён.')
                raw=response.read(1_000_001)
            if len(raw)>1_000_000: raise ValueError("Ответ модели слишком большой")
            result=json.loads(raw)
            self.last_usage=result.get('usage') if isinstance(result.get('usage'),dict) else None
            if result['choices'][0].get('finish_reason') in ('length','max_tokens'):
                raise ModelError('Ответ модели обрезан по лимиту токенов. Ваш текст сохранён; сузьте материал или увеличьте лимит ответа.')
            content=result["choices"][0]["message"]["content"]
            if not isinstance(content,str): raise ValueError("Нет текстового ответа модели")
            content=content.strip()
            if content.startswith("```"):
                content=content.split("\n",1)[1].rsplit("```",1)[0].strip()
            data=json.loads(content)
            if not isinstance(data,dict): raise ValueError("Модель вернула не объект")
            return data
        except Exception as e:
            if isinstance(e,ModelError):raise
            if isinstance(e,ValueError): raise ValueError("Модель вернула некорректный JSON. Ваш текст сохранён.") from e
            raise ValueError("Не удалось получить ответ модели ("+type(e).__name__+"). Проверьте адрес, ключ и доступность сервера.") from e
        finally:connection.close()

