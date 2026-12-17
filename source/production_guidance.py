"""Pinned, progressively disclosed production guidance; execution stays with host."""
import copy,hashlib,json,re
from pathlib import Path

ROOT=Path(__file__).with_name('workflow_guides')/'production'/'blender'
KINDS={'models','vfx','animation'}

def _hash(data):return hashlib.sha256(data).hexdigest()

def catalog():
    raw=(ROOT/'catalog.json').read_bytes();value=json.loads(raw)
    if value.get('schema')!=1:raise ValueError('制作指导清单版本无效。')
    for stage,row in value['stages'].items():
        if not re.fullmatch('[a-z_]{1,32}',stage) or row['file']!=stage+'.md':raise ValueError('制作指导路径无效。')
        if _hash((ROOT/row['file']).read_bytes())!=row['sha256']:raise ValueError('制作指导内容与清单指纹不符：'+stage)
    return value,_hash(raw)

def prepare(kind):
    if kind not in KINDS:return None
    value,sha=catalog();stages=[]
    for stage,row in value['stages'].items():
        if kind in row['kinds']:
            stages.append(dict(stage=stage,title=row['title'],condition=row['condition'],sha256=row['sha256']))
    first=next(r for r in stages if r['stage']=='reference')
    return dict(schema=1,version=value['version'],catalog_sha256=sha,upstream=copy.deepcopy(value['upstream']),
        stages=stages,initial=dict(first,instructions=(ROOT/'reference.md').read_text(encoding='utf-8')),
        execution='host_application_tools',quality_improvement_measured=False,
        instruction='这是映造内部制作指导，不是新的执行Agent。进入相应工序用plugin_workflow(action=guide,context_id=当前ID,stage=阶段)按需读取；条件工序由真实目标约束决定。技术自审脚本用action=audit_script；返回脚本不表示已执行，须由宿主Blender工具执行并沿原外部步骤回写。')

def stage(bound,name):
    if not bound:raise ValueError('此准备记录没有版本化制作指导，请重新prepare。')
    value,sha=catalog()
    if sha!=bound['catalog_sha256']:raise ValueError('制作指导版本已变化，请重新prepare并沿原任务修订，不沿旧指纹执行。')
    allowed={r['stage'] for r in bound['stages']}
    if name not in allowed:raise ValueError('此工作流不包含该制作阶段。')
    row=value['stages'][name]
    return dict(stage=name,title=row['title'],condition=row['condition'],instructions=(ROOT/row['file']).read_text(encoding='utf-8'),
        sha256=row['sha256'],catalog_sha256=sha,sources=copy.deepcopy(row['sources']),license='MIT; adapted with retained upstream notice',
        model_calls=0,executed=False)

def audit_script(bound,collection,texture_resolution=None):
    # Validate the frozen catalogue before returning code from this installed version.
    stage(bound,'qa')
    if not isinstance(collection,str) or not collection.strip() or len(collection)>120 or any(ord(c)<32 for c in collection):raise ValueError('需要明确的归属collection名称，最多120字。')
    if texture_resolution is not None and (type(texture_resolution)is not int or not 1<=texture_resolution<=16384):raise ValueError('实际目标贴图尺寸须为1～16384整数；未知时不填写。')
    code='''import bpy,bmesh,json,math,hashlib
_yz_name=COLLECTION_NAME
_yz_resolution=TEXTURE_RESOLUTION
_yz_col=bpy.data.collections.get(_yz_name)
if _yz_col is None:raise ValueError("Owned collection not found: "+_yz_name)
_yz_scale=bpy.context.scene.unit_settings.scale_length
_yz_graph=bpy.context.evaluated_depsgraph_get()
_yz_rows=[]
for _yz_obj in sorted(_yz_col.all_objects,key=lambda o:o.name):
    if _yz_obj.type!='MESH':continue
    _yz_eval=_yz_obj.evaluated_get(_yz_graph)
    _yz_mesh=_yz_eval.to_mesh()
    try:
        _yz_mesh.calc_loop_triangles()
        _yz_uv=_yz_mesh.uv_layers.active
        _yz_area=0.0;_yz_uv_area=0.0;_yz_degenerate=0
        for _yz_tri in _yz_mesh.loop_triangles:
            _yz_p=[_yz_eval.matrix_world@_yz_mesh.vertices[i].co for i in _yz_tri.vertices]
            _yz_a=(_yz_p[1]-_yz_p[0]).cross(_yz_p[2]-_yz_p[0]).length*0.5*_yz_scale*_yz_scale
            _yz_area+=_yz_a
            if _yz_a<=1e-12:_yz_degenerate+=1
            if _yz_uv:
                _yz_t=[_yz_uv.data[i].uv for i in _yz_tri.loops]
                _yz_uv_area+=abs((_yz_t[1].x-_yz_t[0].x)*(_yz_t[2].y-_yz_t[0].y)-(_yz_t[1].y-_yz_t[0].y)*(_yz_t[2].x-_yz_t[0].x))*0.5
        _yz_bm=bmesh.new()
        try:
            _yz_bm.from_mesh(_yz_mesh)
            _yz_boundary=sum(e.is_boundary for e in _yz_bm.edges)
            _yz_nonmanifold=sum(not e.is_manifold for e in _yz_bm.edges)
        finally:_yz_bm.free()
        _yz_rigs=[m.object for m in _yz_obj.modifiers if m.type=='ARMATURE' and m.object]
        _yz_deform={b.name for r in _yz_rigs for b in r.data.bones if b.use_deform}
        _yz_groups={g.index for g in _yz_obj.vertex_groups if g.name in _yz_deform}
        _yz_weights=[[g.weight for g in v.groups if g.group in _yz_groups and g.weight>1e-6] for v in _yz_obj.data.vertices] if _yz_rigs else None
        _yz_rows.append(dict(name=_yz_obj.name,triangles=len(_yz_mesh.loop_triangles),vertices=len(_yz_mesh.vertices),
            world_surface_area_m2=_yz_area,uv_triangle_area_sum=_yz_uv_area,has_active_uv=bool(_yz_uv),
            texel_density_px_per_m=(_yz_resolution*math.sqrt(_yz_uv_area/_yz_area)) if _yz_resolution and _yz_uv and _yz_area>0 else None,
            density_assumption='Caller-specified square texture; triangle-area mean; overlap/stretch require separate inspection',
            boundary_edges=_yz_boundary,nonmanifold_edges_including_boundaries=_yz_nonmanifold,degenerate_triangles=_yz_degenerate,
            deform_weights=None if _yz_weights is None else dict(max_influences=max((len(w) for w in _yz_weights),default=0),unweighted_vertices=sum(not w for w in _yz_weights),unnormalized_vertices=sum(bool(w) and abs(sum(w)-1)>1e-4 for w in _yz_weights)),
            armatures=[r.name for r in _yz_rigs]))
    finally:_yz_eval.to_mesh_clear()
_yz_actions={}
for _yz_owner in _yz_col.all_objects:
    _yz_ad=_yz_owner.animation_data
    if not _yz_ad:continue
    _yz_used=([_yz_ad.action] if _yz_ad.action else [])+[s.action for t in _yz_ad.nla_tracks for s in t.strips if s.action]
    for _yz_action in _yz_used:_yz_actions[_yz_action.name]=dict(name=_yz_action.name,frame_range=list(_yz_action.frame_range))
_yz_report=dict(schema=1,blender_version=bpy.app.version_string,scene_file=bpy.data.filepath,collection=_yz_name,
    scope='Only named collection geometry and its object action metadata; armatures outside this collection require separate inspection',
    texture_resolution=_yz_resolution,objects=_yz_rows,bound_actions=list(_yz_actions.values()),facts_only=True,visual_quality_accepted=False,
    pending=['Reference and silhouette comparison','UV overlap and local stretching','Complete deformation and motion playback','Target engine import and readback'])
print('YINGZAO_ASSET_AUDIT '+json.dumps(_yz_report,ensure_ascii=False))
'''.replace('TEXTURE_RESOLUTION',repr(texture_resolution),1).replace('COLLECTION_NAME',json.dumps(collection,ensure_ascii=True),1)
    return dict(code=code,sha256=_hash(code.encode()),catalog_sha256=bound['catalog_sha256'],collection=collection,
        texture_resolution=texture_resolution,executed=False,model_calls=0,execution='host_blender_mcp_or_owned_adapter',
        instruction='仅在已确认归属的Blender场景执行该只读代码。结果是技术事实，不代表视觉/动作/游戏验收。保存实际输出并通过原plugin_external_step回写，不把返回代码记为已检查。')
