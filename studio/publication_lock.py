"""Order local approval changes against the actual start/completion of a provider write."""
import threading
from functools import wraps
from pathlib import Path
_LOCK=threading.Lock();_BY_PATH={}
def for_path(path):
 with _LOCK:return _BY_PATH.setdefault(str(Path(path).resolve()),threading.RLock())
def ordered(method):
 @wraps(method)
 def call(self,*args,**kwargs):
  store=getattr(self,'store',self)
  with for_path(store.path):return method(self,*args,**kwargs)
 return call
