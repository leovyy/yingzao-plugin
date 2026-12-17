"""Executed by Blender. Loopback-only, fixed read-only scene inspection."""
import json,socket,threading,queue
import bpy

commands=queue.Queue(maxsize=16)
def listen():
    with socket.socket() as server:
        server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);server.bind(('127.0.0.1',19876));server.listen(4)
        while True:
            connection,_=server.accept();connection.settimeout(12)
            try:
                data=connection.recv(8192)
                if not data:connection.close();continue
                request=json.loads(data)
                if request.get('type')!='get_scene_info':raise ValueError('Only get_scene_info is supported')
                response=queue.Queue(maxsize=1);commands.put((request,response),timeout=1)
                result=response.get(timeout=10);connection.sendall(json.dumps(result).encode())
            except Exception as exc:
                try:connection.sendall(json.dumps({'status':'error','message':str(exc)}).encode())
                except OSError:pass
            finally:connection.close()
def pump():
    for _ in range(4):
        try:request,response=commands.get_nowait()
        except queue.Empty:break
        try:response.put({'status':'success','result':{'name':bpy.context.scene.name,'objects':[{'name':o.name,'type':o.type,'location':list(o.location)} for o in list(bpy.context.scene.objects)[:300]],'count':len(bpy.context.scene.objects)}})
        except Exception as exc:response.put({'status':'error','message':str(exc)})
    return .1
bpy.app.timers.register(pump,persistent=True);threading.Thread(target=listen,daemon=True).start()
