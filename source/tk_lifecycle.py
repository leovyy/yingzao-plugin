"""Keep automatic cyclic collection of Tk objects on their owning thread.

Tk Variable/Image finalizers call Tcl. A worker allocating JSON dictionaries
must not become the thread that collects an already-closed dialog's cycles.
This controls automatic GC only; code must not explicitly collect on workers.
"""
import gc
import threading

_OWNERS=set()
_PREVIOUS_ENABLED=None


def _main_thread():
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError('Tk lifecycle operations require the main thread.')


class UiGcGuard:
    def __init__(self,root,*,interval_ms=1000,full_interval_ms=10000):
        _main_thread()
        global _PREVIOUS_ENABLED
        self.root=root;self.closed=False;self._timer=None;self._idle=None;self._ticks=0
        self.interval_ms=max(1,int(interval_ms));self._full_every=max(1,int(full_interval_ms)//self.interval_ms)
        self.collection_count=0
        if not _OWNERS:_PREVIOUS_ENABLED=gc.isenabled()
        _OWNERS.add(self);gc.disable()
        root._yingzao_gc_guard=self
        root.bind('<Destroy>',self._destroyed,add='+')
        self._timer=root.after(self.interval_ms,self._periodic)

    def _destroyed(self,event):
        if event.widget is self.root:self.close()

    def _collect(self,full=False):
        _main_thread()
        if self.closed:return
        gc.collect(2 if full else 0);self.collection_count+=1

    def _periodic(self):
        self._timer=None
        if self.closed:return
        self._ticks+=1;self._collect(self._ticks%self._full_every==0)
        if not self.closed:self._timer=self.root.after(self.interval_ms,self._periodic)

    def request_collection(self):
        _main_thread()
        if self.closed or self._idle is not None:return
        def collect_after_callback():
            self._idle=None;self._collect(full=True)
        self._idle=self.root.after_idle(collect_after_callback)

    def close(self):
        _main_thread()
        global _PREVIOUS_ENABLED
        if self.closed:return
        root=self.root
        for token in (self._timer,self._idle):
            if token is not None:
                try:root.after_cancel(token)
                except Exception:pass
        self._timer=self._idle=None
        # Still disabled while finalizing closed dialog cycles on the UI thread.
        gc.collect();self.collection_count+=1
        self.closed=True;self.root=None
        if getattr(root,'_yingzao_gc_guard',None) is self:root._yingzao_gc_guard=None
        _OWNERS.discard(self)
        if not _OWNERS:
            if _PREVIOUS_ENABLED:gc.enable()
            else:gc.disable()
            _PREVIOUS_ENABLED=None


def ensure_ui_gc_guard(root):
    _main_thread()
    current=getattr(root,'_yingzao_gc_guard',None)
    return current if current is not None and not current.closed else UiGcGuard(root)


def collect_after_ui_callback(root):
    """Run after a dialog's current destroy/apply callbacks release their frames."""
    _main_thread()
    ensure_ui_gc_guard(root).request_collection()
