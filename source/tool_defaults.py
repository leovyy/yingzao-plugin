"""Allowlisted local tool defaults, shared by windows and desktop drop jobs."""
import copy,json,os
from pathlib import Path

DEFAULTS={'erase':{'format':'PNG','quality':85,'tolerance':20,'all_white':False},
          'compress':{'preset':'lossless','output_format':'smart'},
          'slice':{'mode':'auto','backend':'intelligent','padding':2,'white':False,'tolerance':20}}

def validate(action,values):
    result=copy.deepcopy(DEFAULTS[action])
    if not isinstance(values,dict):return result
    for key,value in values.items():
        if key not in result:continue
        if key in ('quality','tolerance','padding'):
            try:value=int(value)
            except (ValueError,TypeError):continue
            low,high={'quality':(1,100),'tolerance':(0,100),'padding':(0,32)}[key]
            if not low<=value<=high:continue
        elif key in ('white','all_white'):
            if type(value) is not bool:continue
        else:
            choices={'format':('PNG','WEBP_LOSSLESS'),'preset':('balanced','lossless','small'),
                     'output_format':('smart','PNG','JPEG','WEBP','AVIF','WEBP_LOSSLESS'),
                     'mode':('auto','ui','illustration','text'),
                     'backend':('intelligent','birefnet','efficient_sam','rembg')}
            if value not in choices[key]:continue
        result[key]=value
    return result

def store_for(controller):
    cached=getattr(controller,'local_tool_defaults',None)
    if isinstance(cached,dict):return cached
    raw={};path=getattr(controller,'tool_defaults_path',None)
    if isinstance(path,(str,os.PathLike)):
        try:
            p=Path(path)
            if p.stat().st_size<=16384:raw=json.loads(p.read_text(encoding='utf-8'))
        except (OSError,ValueError):pass
    if not isinstance(raw,dict):raw={}
    result={key:validate(key,raw.get(key)) for key in DEFAULTS}
    controller.local_tool_defaults=result
    return result

def get_defaults(controller,action):return copy.deepcopy(store_for(controller)[action])

def set_defaults(controller,action,values):
    store=store_for(controller);store[action]=validate(action,values)
    path=getattr(controller,'tool_defaults_path',None)
    if isinstance(path,(str,os.PathLike)):
        path=Path(path);temporary=path.with_suffix('.tmp')
        temporary.write_text(json.dumps(store,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(path)
    return copy.deepcopy(store[action])

def bind_defaults(controller,action,bindings,window=None):
    """bindings map persisted key -> (Tk variable, value-to-label mapping or None)."""
    if window is not None:
        from tk_lifecycle import ensure_ui_gc_guard
        ensure_ui_gc_guard(window._root())
    defaults=get_defaults(controller,action)
    for key,(var,labels) in bindings.items():var.set(labels[defaults[key]] if labels else defaults[key])
    def changed(*args):
        values=get_defaults(controller,action)
        try:
            for key,(var,labels) in bindings.items():
                value=var.get()
                if labels:value={v:k for k,v in labels.items()}[value]
                if key in ('quality','tolerance','padding'):value=int(value)
                values[key]=value
            set_defaults(controller,action,values)
        except (ValueError,KeyError,TypeError):pass # Incomplete spinbox edits are not saved.
        except OSError:
            controller.local_tool_defaults[action]=validate(action,values)
    traces=[(var,var.trace_add('write',changed)) for var,_ in bindings.values()]
    if window is not None:
        def cleanup(event):
            if event.widget is not window:return
            for var,token in traces:
                try:var.trace_remove('write',token)
                except Exception:pass
        window.bind('<Destroy>',cleanup,add='+')

