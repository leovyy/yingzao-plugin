"""Use Mozhou's already selected connection; never copy credentials into Yingzao."""
import json
import os
from urllib.request import Request, urlopen, build_opener, ProxyHandler


class MozhouTextExecutor:
    backend='connected_model'
    config={}

    def call(self,path,payload):
        if path!='responses':raise ValueError('墨舟当前连接未提供此请求类型。')
        return call('responses',payload)


def call(path,payload):
    base=os.environ.get('YINGZAO_MOZHOU_GATEWAY_URL','')
    token=os.environ.get('YINGZAO_MOZHOU_GATEWAY_TOKEN','')
    from urllib.parse import urlsplit
    url=urlsplit(base)
    if url.scheme!='http' or url.hostname!='127.0.0.1' or not token:raise ValueError('墨舟模型通道尚未连接。内部 API 不是前置条件。')
    request=Request(base,method='POST',headers={'Content-Type':'application/json','X-Mozhou-Plugin':token},data=json.dumps(dict(path=path,payload=payload),ensure_ascii=False).encode('utf-8'))
    opener=build_opener(ProxyHandler({}))
    try:
        with opener.open(request,timeout=1800) as response:return json.load(response)
    except Exception as error:
        raise ValueError('墨舟模型通道未完成原请求，请核对墨舟中的连接与任务状态；没有改用内部 API。') from error


# Only clients started inside this embedded process are affected by its switch.
import threading
import weakref
_clients=weakref.WeakSet()
_guard=threading.RLock()
_stopped=threading.Event()
def ensure_running():
    if _stopped.is_set():raise ValueError('映造已关闭，墨舟内的制作已停止。')
def register(client):
    ensure_running()
    with _guard:_clients.add(client)
def unregister(client):
    with _guard:_clients.discard(client)
def resume():
    _stopped.clear()
    if os.environ.get('YINGZAO_MOZHOU_GATEWAY_URL'):
        try:call('resume',{})
        except Exception:pass
def stop(notify=True):
    _stopped.set()
    if notify and os.environ.get('YINGZAO_MOZHOU_GATEWAY_URL'):
        try:call('stop',{})
        except Exception:pass
    with _guard:clients=list(_clients)
    for client in clients:
        try:
            if getattr(client,'mozhou_thread_id',None) and getattr(client,'mozhou_turn_id',None):
                client.write(dict(id='mozhou-stop',method='turn/interrupt',params=dict(threadId=client.mozhou_thread_id,turnId=client.mozhou_turn_id)))
        except Exception:pass
    for client in clients:
        try:client.close()
        except Exception:pass
