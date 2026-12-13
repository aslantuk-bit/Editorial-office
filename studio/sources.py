
"""Bounded public source reader. HTTP connections are pinned to validated public IPs."""
import http.client
import ipaddress
import re
import socket
import ssl
import uuid
import zlib
import threading
from concurrent.futures import Future
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit, urljoin, urlunsplit
from .tls import tls_context
from .network import request_deadline

MAX_BYTES=2_000_000

def public_url_shape(url):
    try:
        p=urlsplit(url)
        if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.port not in (None,80,443): return False
        host=p.hostname.rstrip('.').lower()
        if host in ('localhost','localhost.localdomain') or host.endswith(('.local','.localhost','.internal','.test')): return False
        try: return ipaddress.ip_address(host).is_global
        except ValueError:
            if host.isdigit(): return False
            try: return ipaddress.ip_address(socket.inet_ntoa(socket.inet_aton(host))).is_global
            except OSError: return '.' in host
    except ValueError: return False

_DNS_SLOTS=threading.BoundedSemaphore(4)
def _resolve(host,port):
    if not _DNS_SLOTS.acquire(False):raise ValueError('DNS временно занят; источник будет проверен в следующем обходе')
    result=Future()
    def work():
        try:result.set_result(socket.getaddrinfo(host,port,type=socket.SOCK_STREAM))
        except Exception:result.set_exception(OSError('DNS недоступен'))
        finally:_DNS_SLOTS.release()
    try:threading.Thread(target=work,daemon=True).start()
    except RuntimeError:_DNS_SLOTS.release();raise OSError('DNS недоступен') from None
    return result.result(timeout=10)

def decode_body(raw,encoding):
    if encoding in ('','identity'):return raw
    if encoding not in ('gzip','deflate'):raise ValueError('Этот тип сжатия источника не поддерживается')
    try:
        decoder=zlib.decompressobj(16+zlib.MAX_WBITS if encoding=='gzip' else zlib.MAX_WBITS)
        body=decoder.decompress(raw,MAX_BYTES+1)
        if len(body)>MAX_BYTES or decoder.unconsumed_tail:raise ValueError('Распакованный источник больше 2 МБ')
        if not decoder.eof:raise ValueError('Неполный сжатый ответ источника')
        return body
    except zlib.error:raise ValueError('Повреждённый сжатый ответ источника') from None

def validate_public_url(url):
    p=urlsplit(url)
    if p.scheme not in ("https","http") or not p.hostname or p.username or p.password:
        raise ValueError("Нужна публичная ссылка HTTP(S) без логина и пароля")
    if p.port not in (None,80,443):
        raise ValueError("Для источников разрешены только стандартные порты")
    try: addresses=_resolve(p.hostname,p.port or (443 if p.scheme=="https" else 80))
    except OSError as e: raise ValueError("Не удалось определить адрес источника") from e
    ips=list(dict.fromkeys(a[4][0] for a in addresses))
    if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
        raise ValueError("Локальные и частные адреса не используются как интернет-источники")
    return p,ips[0]

class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,hostname,ip,port):
        super().__init__(hostname,port,timeout=15,context=tls_context())
        self.public_ip=ip
    def connect(self):
        raw=socket.create_connection((self.public_ip,self.port),timeout=self.timeout)
        self.sock=self._context.wrap_socket(raw,server_hostname=self.host)

def fetch_public(url, redirects=0, headers=None):
    if redirects>4: raise ValueError("Слишком много перенаправлений источника")
    p,ip=validate_public_url(url)
    port=p.port or (443 if p.scheme=="https" else 80)
    connection=PinnedHTTPS(p.hostname,ip,port) if p.scheme=="https" else http.client.HTTPConnection(ip,port,timeout=15)
    try:
        path=urlunsplit(("", "", p.path or "/", p.query, ""))
        with request_deadline(connection,20) as attach:
            connection.request("GET",path,headers={"Host":p.hostname,"User-Agent":"EditorialStudio/0.1 (source research)","Accept-Encoding":"identity",**(headers or {})})
            response=connection.getresponse();attach(response)
            raw=response.read(MAX_BYTES+1)
        if response.status in (301,302,303,307,308):
            target=response.getheader("Location")
            if not target: raise ValueError("Пустое перенаправление")
            return fetch_public(urljoin(url,target),redirects+1,headers)
        if response.status!=200: raise ValueError("Источник вернул HTTP "+str(response.status))
        if len(raw)>MAX_BYTES: raise ValueError("Источник больше 2 МБ. Добавьте нужный фрагмент вручную.")
        raw=decode_body(raw,response.getheader('Content-Encoding','identity').lower())
        content_type=response.getheader("Content-Type","text/plain")
        charset=re.search(r"charset=([\w-]+)",content_type)
        encoding=charset.group(1) if charset else "utf-8"
        cookies=[c.split(";",1)[0] for c in (response.msg.get_all("Set-Cookie") or [])]
        if "pdf" in content_type.lower() or "officedocument" in content_type.lower():return {"url":url,"content_type":content_type,"text":"","raw":raw,"cookies":cookies}
        try: text=raw.decode(encoding,errors="replace")
        except LookupError: text=raw.decode("utf-8",errors="replace")
        return {"url":url,"content_type":content_type,"text":text,"cookies":cookies}
    finally: connection.close()

class TextReader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden=0;self.in_title=False;self.title=[];self.parts=[]
    def handle_starttag(self,tag,attrs):
        if tag in ("script","style","noscript","svg","template"): self.hidden+=1
        if tag=="title": self.in_title=True
        if tag in ("p","div","article","section","li","h1","h2","h3","br","tr"): self.parts.append("\n")
    def handle_endtag(self,tag):
        if tag in ("script","style","noscript","svg","template"): self.hidden=max(0,self.hidden-1)
        if tag=="title": self.in_title=False
        if tag in ("p","div","li","article","h1","h2","h3"): self.parts.append("\n")
    def handle_data(self,data):
        if self.in_title: self.title.append(data)
        elif not self.hidden: self.parts.append(data)

def extract_html(html):
    parser=TextReader();parser.feed(html)
    lines=[re.sub(r"\s+"," ",s).strip() for s in "".join(parser.parts).splitlines()]
    return {"title":"".join(parser.title).strip(),"text":"\n".join(s for s in lines if s)}

class ArticleReader(TextReader):
    """Prefer semantic article content for reading copies, excluding site furniture."""
    VOID = {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}
    BLOCKS = {'p','div','section','li','h1','h2','h3','br','tr'}
    BODY = re.compile(r'(?:^|[\s_-])(?:article[-_]body|entry[-_]content|post[-_]body|story[-_](?:page[-_])?body)(?:$|[\s_-])',re.I)
    OMIT = re.compile(r'(?:^|[\s_-])(?:related(?:[-_]stories|[-_]posts)?|breadcrumb|social[-_]share|share[-_]tools|feedback[-_]cta)(?:$|[\s_-])',re.I)
    def __init__(self):
        super().__init__()
        self.context = []
        self.captures = []
    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        attrs=dict(attrs);marker=(attrs.get('id') or '')+' '+(attrs.get('class') or '')
        kind='body' if attrs.get('itemprop')=='articleBody' or self.BODY.search(marker) else tag if tag in ('article','main') else None
        capture={'tag':kind,'parts':[]} if kind else None
        omitted=tag in ('nav','header','footer','aside') or bool(self.OMIT.search(marker))
        if tag not in self.VOID:
            self.context.append((tag,capture,omitted))
            if capture is not None:self.captures.append(capture)
        if tag in self.BLOCKS:self.append_article('\n')
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in self.VOID:self.handle_endtag(tag)
    def handle_endtag(self, tag):
        if tag in self.BLOCKS:self.append_article('\n')
        super().handle_endtag(tag)
        names=[name for name,_,_ in self.context]
        if tag in names:del self.context[len(names)-1-names[::-1].index(tag):]
    def append_article(self,data):
        if self.hidden or any(omitted for _,_,omitted in self.context):return
        for _,capture,_ in self.context:
            if capture is not None:capture['parts'].append(data)
    def handle_data(self,data):
        super().handle_data(data)
        self.append_article(data)
    def article_text(self):
        for tag in ('body','article','main'):
            texts=[]
            for capture in self.captures:
                if capture['tag']!=tag:continue
                lines=[re.sub(r'\s+',' ',line).strip() for line in ''.join(capture['parts']).splitlines()]
                texts.append('\n'.join(line for line in lines if line))
            longest=max(texts,key=len,default='')
            if len(longest)>=30:return longest
        return ''

class LinkReader(HTMLParser):
    CONTEXT_TAGS={'nav','header','footer','aside','article','main'}
    def __init__(self,base):
        super().__init__(convert_charrefs=True)
        self.base=base;self.links=[];self.seen=set();self.current=None
        self.context=[];self.candidates={}
    def handle_starttag(self,tag,attrs):
        if tag in self.CONTEXT_TAGS:self.context.append(tag)
        if tag=='a':
            self.current=None
            href=dict(attrs).get('href','')
            url=urljoin(self.base,href)
            if not href or not public_url_shape(url):return
            if url not in self.seen:
                if len(self.seen)>=2000:return
                self.seen.add(url)
            navigation=any(t in self.context for t in ('nav','header','footer','aside'))
            content=any(t in self.context for t in ('article','main'))
            external=urlsplit(url).hostname!=urlsplit(self.base).hostname
            priority=(navigation,not content,not external)
            self.current={'url':url,'parts':[],'length':0,'priority':priority}
    def handle_data(self,data):
        if self.current:
            remaining=180-self.current['length']
            if remaining>0:
                part=data[:remaining]
                self.current['parts'].append(part);self.current['length']+=len(part)
    def handle_endtag(self,tag):
        if tag=='a' and self.current:
            item=self.current;self.current=None;url=item['url']
            prior=self.candidates.get(url)
            if prior is None or item['priority']<prior['priority']:
                self.candidates[url]={'url':url,'title':re.sub(r'\s+',' ',''.join(item['parts'])).strip(),'priority':item['priority']}
        if tag in self.CONTEXT_TAGS and tag in self.context:
            index=len(self.context)-1-self.context[::-1].index(tag)
            del self.context[index:]

def extract_links(html,base,limit=80):
    parser=LinkReader(base);parser.feed(html)
    return [{'url':item['url'],'title':item['title']} for item in sorted(parser.candidates.values(),key=lambda item:item['priority'])[:limit]]

PDF_SCRIPT=("ObjC.import('Foundation');ObjC.import('PDFKit');function run(argv){"
            "var d=$.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(argv[0]));"
            "if(!d||d.isNil())return '';var t=d.string;return t.isNil()?'':t.js}")

def pdf_text(raw):
    """Text layer of a PDF through the system PDFKit; no third-party parser."""
    import os,subprocess,tempfile
    if not isinstance(raw,(bytes,bytearray)) or not raw.startswith(b"%PDF"):raise ValueError("Файл PDF повреждён или не является PDF.")
    fd,path=tempfile.mkstemp(suffix=".pdf")
    try:
        with os.fdopen(fd,"wb") as f:f.write(raw)
        try:done=subprocess.run(["/usr/bin/osascript","-l","JavaScript","-e",PDF_SCRIPT,path],capture_output=True,timeout=30)
        except (OSError,subprocess.TimeoutExpired) as e:raise ValueError("PDF не удалось прочитать.") from e
        text=done.stdout.decode("utf-8","replace").strip() if done.returncode==0 else ""
    finally:
        os.unlink(path)
    if len(text)<30:raise ValueError("В PDF нет текстового слоя. Вставьте нужный фрагмент вручную.")
    return text

def read_source(url, prefer_article=False):
    from . import lawmakers
    special=lawmakers.read_page(url)
    if special:
        return dict(id=uuid.uuid4().hex,url=special["url"],title=special["title"],text=special["text"],links=[],read_status="read",provenance="direct",
                    authority="official",fetched_at=datetime.now(timezone.utc).isoformat(),published_at=special.get("published_at"))
    result=fetch_public(url)
    if "html" in result["content_type"]:
        parsed=extract_html(result["text"])
        if prefer_article:
            reader=ArticleReader();reader.feed(result["text"])
            parsed['text']=reader.article_text() or parsed['text']
    elif "text/plain" in result["content_type"]: parsed={"title":url,"text":result["text"]}
    elif "pdf" in result["content_type"].lower():
        name=urlsplit(result["url"]).path.rstrip("/").rsplit("/",1)[-1] or result["url"]
        parsed={"title":name,"text":pdf_text(result.get("raw"))}
    else: raise ValueError("Этот формат пока не поддерживается. Вставьте текст нужного фрагмента.")
    if len(parsed["text"].strip())<30: raise ValueError("Страница не содержит доступного текста. Вставьте фрагмент вручную.")
    links=extract_links(result['text'],result['url']) if 'html' in result['content_type'] else []
    return dict(id=uuid.uuid4().hex,url=result["url"],**parsed,links=links,read_status="read",provenance="direct",
                authority="unclassified",fetched_at=datetime.now(timezone.utc).isoformat(),published_at=None)

def parse_date(value):
    if not value: return None
    try: d=datetime.fromisoformat(value.strip().replace("Z","+00:00"))
    except ValueError:
        try: d=parsedate_to_datetime(value.strip())
        except (ValueError,TypeError): return None
    if d.tzinfo is None: return None
    return d.astimezone(timezone.utc).isoformat()

def parse_feed(xml,base_url):
    if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper(): raise ValueError("Неподдерживаемая структура RSS")
    root=ET.fromstring(xml);items=[];seen=set()
    for e in root.iter():
        if e.tag.split("}")[-1] not in ("item","entry"): continue
        fields={child.tag.split("}")[-1]:child for child in e}
        def text(name):
            child=fields.get(name)
            return "".join(child.itertext()).strip() if child is not None else ""
        link=fields.get("link")
        href=(link.attrib.get("href") or text("link")) if link is not None else ""
        url=urljoin(base_url,href)
        if not href or url in seen or not public_url_shape(url): continue
        seen.add(url)
        items.append(dict(title=text("title") or url,url=url,published_at=parse_date(text("pubDate") or text("published")),updated_at=parse_date(text("updated")),feed=base_url))
        if len(items)>=100: break
    return items

