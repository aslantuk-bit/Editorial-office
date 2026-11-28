"""Total request deadline in addition to per-operation socket timeouts."""
import socket
import threading
from contextlib import contextmanager

@contextmanager
def request_deadline(connection,seconds):
    response=[None];expired=threading.Event()
    def abort():
        expired.set()
        sockets=[getattr(connection,'sock',None)]
        if response[0] is not None:
            raw=getattr(getattr(response[0],'fp',None),'raw',None)
            sockets.append(getattr(raw,'_sock',None))
        for sock in sockets:
            if sock:
                try:sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
                try:sock.close()
                except OSError:pass
    timer=threading.Timer(seconds,abort);timer.daemon=True;timer.start()
    try:
        yield lambda r:response.__setitem__(0,r)
        if expired.is_set():raise TimeoutError('Истёк общий срок запроса')
    finally:timer.cancel()
