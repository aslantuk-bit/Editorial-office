"""Single owner for one data directory, including across ports."""
import fcntl,os
from pathlib import Path
class WorkspaceLock:
 def __init__(self,directory):self.path=Path(directory)/'server.lock';self.file=None
 def __enter__(self):
  self.path.parent.mkdir(parents=True,exist_ok=True)
  fd=os.open(self.path,os.O_RDWR|os.O_CREAT,0o600);self.file=os.fdopen(fd,'r+')
  try:fcntl.flock(self.file.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:
   self.file.close();self.file=None;raise ValueError('Эта база редакции уже открыта другим сервером. Откройте действующий экземпляр.')
  self.file.seek(0);self.file.truncate();self.file.write(str(os.getpid()));self.file.flush();return self
 def __exit__(self,*args):
  if self.file:self.file.close();self.file=None
