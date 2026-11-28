
"""macOS Keychain via Security.framework. Secrets never enter argv or the SQLite database."""
import ctypes as C
import sys
import threading
import re
from contextlib import contextmanager
from .local_identity import local_identity
SERVICE=local_identity()["service_label"]

class Keychain:
    def __init__(self):
        self.sec=None
        self._ready=False
        self._load_lock=threading.Lock()
    def _load(self):
        with self._load_lock:
            if not self._ready:self._initialize()
    def _initialize(self):
        if sys.platform!="darwin": raise ValueError("Защищённое хранение ключей этой версии требует связку ключей macOS")
        self.cf=C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self.sec=C.CDLL("/System/Library/Frameworks/Security.framework/Security")
        signatures={
            "CFStringCreateWithCString":([C.c_void_p,C.c_char_p,C.c_uint32],C.c_void_p),
            "CFDataCreate":([C.c_void_p,C.c_void_p,C.c_long],C.c_void_p),
            "CFDictionaryCreateMutable":([C.c_void_p,C.c_long,C.c_void_p,C.c_void_p],C.c_void_p),
            "CFDictionarySetValue":([C.c_void_p,C.c_void_p,C.c_void_p],None),
            "CFRelease":([C.c_void_p],None),"CFDataGetLength":([C.c_void_p],C.c_long),
            "CFDataGetBytePtr":([C.c_void_p],C.c_void_p)}
        for name,(args,result) in signatures.items():
            f=getattr(self.cf,name);f.argtypes=args;f.restype=result
        for name,args in (("SecItemAdd",[C.c_void_p,C.c_void_p]),("SecItemUpdate",[C.c_void_p,C.c_void_p]),("SecItemCopyMatching",[C.c_void_p,C.POINTER(C.c_void_p)]),("SecItemDelete",[C.c_void_p])):
            f=getattr(self.sec,name);f.argtypes=args;f.restype=C.c_int32
        self._ready=True
    def const(self,name):
        library=self.cf if name.startswith("kCF") else self.sec
        return C.c_void_p.in_dll(library,name).value
    @contextmanager
    def dictionary(self,values):
        self._load();objects=[]
        keys=C.c_byte.in_dll(self.cf,"kCFTypeDictionaryKeyCallBacks")
        vals=C.c_byte.in_dll(self.cf,"kCFTypeDictionaryValueCallBacks")
        d=self.cf.CFDictionaryCreateMutable(None,0,C.byref(keys),C.byref(vals))
        try:
            for key,value in values.items():
                if isinstance(value,bytes):
                    buf=C.create_string_buffer(value);v=self.cf.CFDataCreate(None,buf,len(value));objects.append(v)
                elif isinstance(value,str) and value.startswith("@"):
                    v=self.const(value[1:])
                else:
                    v=self.cf.CFStringCreateWithCString(None,str(value).encode(),0x08000100);objects.append(v)
                self.cf.CFDictionarySetValue(d,self.const(key),v)
            yield d
        finally:
            self.cf.CFRelease(d)
            for obj in objects: self.cf.CFRelease(obj)
    def query(self,id):
        if not isinstance(id,str) or not re.fullmatch('[A-Za-z0-9_-]{1,120}',id):raise ValueError('Недопустимый идентификатор секрета')
        return {"kSecClass":"@kSecClassGenericPassword","kSecAttrService":SERVICE,"kSecAttrAccount":id}
    def _check(self,status):
        if status!=0: raise ValueError("Связка ключей macOS недоступна или доступ не разрешён (код "+str(status)+"). Ключ не записан в базу материалов.")
    def set(self,id,key):
        with self.dictionary(self.query(id)) as query,self.dictionary({"kSecValueData":key.encode()}) as attrs:
            status=self.sec.SecItemUpdate(query,attrs)
        if status==-25300:
            with self.dictionary({**self.query(id),"kSecValueData":key.encode()}) as query:
                status=self.sec.SecItemAdd(query,None)
        self._check(status)
    def get(self,id):
        with self.dictionary({**self.query(id),"kSecReturnData":"@kCFBooleanTrue","kSecMatchLimit":"@kSecMatchLimitOne"}) as query:
            result=C.c_void_p()
            status=self.sec.SecItemCopyMatching(query,C.byref(result))
        if status==-25300:return None
        self._check(status)
        try: return C.string_at(self.cf.CFDataGetBytePtr(result),self.cf.CFDataGetLength(result)).decode()
        finally: self.cf.CFRelease(result)
    def delete(self,id):
        with self.dictionary(self.query(id)) as query: status=self.sec.SecItemDelete(query)
        if status!=-25300:self._check(status)

