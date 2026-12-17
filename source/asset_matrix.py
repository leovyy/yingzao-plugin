"""Expand a finite asset matrix atomically, without models or executable templates."""
import copy
import hashlib
import itertools
import json
import uuid

AXES = {'theme':'主题','subject':'主体','state':'状态','rarity':'稀有度'}


def expand(spec):
    from production_store import asset_spec,MAX_PROJECT_ASSETS
    if not isinstance(spec,dict) or set(spec)-{'axes','asset'}:raise ValueError('矩阵只接受axes和asset。')
    axes=spec.get('axes')
    if not isinstance(axes,dict) or not axes or set(axes)-set(AXES):raise ValueError('矩阵维度为theme、subject、state、rarity。')
    for key,values in axes.items():
        if (not isinstance(values,list) or not 1<=len(values)<=MAX_PROJECT_ASSETS or
            any(not isinstance(v,str) or not v.strip() or len(v)>40 or v!=v.strip() for v in values) or len(set(values))!=len(values)):
            raise ValueError('矩阵各维度须为不重复的非空文字，每项最多40字。')
    total=1
    for values in axes.values():total*=len(values)
    if total>MAX_PROJECT_ASSETS:raise ValueError('矩阵展开超过256件，请拆分任务；未保存部分清单。')
    base=dict(spec.get('asset') or {});base.setdefault('name','矩阵素材')
    clean=asset_spec(base);keys=[key for key in AXES if key in axes]
    digest=hashlib.sha256(json.dumps(spec,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    result=[]
    for values in itertools.product(*(axes[key] for key in keys)):
        combination=dict(zip(keys,values));name='_'.join(values)
        brief='；'.join(AXES[key]+'：'+value for key,value in combination.items())
        row=asset_spec(dict(clean,name=name,prompt=clean['prompt']+'\n本件矩阵设定：'+brief+
            ('\n同主题同主体同稀有度的不同状态保持轮廓、构图、光源与对齐一致，只改变状态要求。' if 'state' in combination else '')))
        family={k:v for k,v in combination.items() if k!='state'}
        row['matrix']={'id':digest,'axes':combination,'family':family}
        result.append(row)
    if len({row['name'] for row in result})!=len(result):raise ValueError('矩阵组合名称有歧义，请调整维度名称。')
    return result


def append(store,pid,spec,expected_revision=None):
    clean=expand(spec);matrix_id=clean[0]['matrix']['id']
    def apply(doc):
        lease=store.execution_lease(pid)
        if lease and (lease['status']!='active' or lease['owner']!=getattr(store._execution_local,'owner',None)):
            raise ValueError('项目已有执行者，请先核对原步骤，再添加矩阵。')
        if any(row.get('matrix',{}).get('id')==matrix_id for row in doc['assets']):return
        if expected_revision is not None and doc['input_revision']!=expected_revision:raise ValueError('任务需求已变化，请刷新后再补充矩阵。')
        if any(row['status']=='running' for row in doc['runs']):raise ValueError('请等待当前制作步骤保存后再添加矩阵。')
        if len(doc['assets'])+len(clean)>256:raise ValueError('矩阵与已有素材合计超过256件。')
        known={row['name'] for row in doc['assets']};refs={row['id'] for row in doc['attachments']}
        if any(row['name'] in known for row in clean):raise ValueError('矩阵名称与现有素材重复，未覆盖现有素材。')
        if any(not set(row['reference_ids'])<=refs for row in clean):raise ValueError('矩阵参考图不属于本项目。')
        expected=doc['settings'].get('expected_asset_count')
        if expected is not None and len(doc['assets'])+len(clean)>expected:raise ValueError('矩阵超过明确的完整清单数量，请先修正任务范围。')
        doc['assets'].extend(dict(copy.deepcopy(row),id=uuid.uuid4().hex,revision=1,locked=False,
            state='draft',current_version=None,versions=[]) for row in clean)
        doc.setdefault('asset_matrices',[]).append({'id':matrix_id,'spec':copy.deepcopy(spec),'count':len(clean)})
        doc['settings']['design_only']=False
        store.event(doc,'矩阵已展开'+str(len(clean))+'件；同项目内恢复，成功项保留，不调用模型。')
    project=store.change(pid,apply)
    return {'project_id':pid,'matrix_id':matrix_id,'matrix_count':len(clean),'asset_count':len(project['assets']),'model_calls':0}
