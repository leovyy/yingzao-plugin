"""Session-only Blender production panel. No global addon/preferences changes."""
import json
from pathlib import Path
import time

import bpy
from mathutils import Euler,Vector
from blender_native_actions import export_header


def owned_rig(scene):
    return scene.objects.get('YZ_Rig') or scene.objects.get('Golem_Rig')


def focus():
    scene=bpy.context.scene
    points=[obj.matrix_world@Vector(corner) for obj in scene.objects if obj.type=='MESH' for corner in obj.bound_box]
    if points:
        low=Vector(tuple(min(p[i] for p in points) for i in range(3)))
        high=Vector(tuple(max(p[i] for p in points) for i in range(3)))
        center=(low+high)/2;extent=max(*(high-low),.1)
    else:center=Vector((0,0,0));extent=2
    for obj in scene.objects:
        if obj.type in ('LIGHT','CAMERA','EMPTY'):obj.hide_set(True)
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type=='VIEW_3D':
                space=area.spaces.active;region=space.region_3d
                region.view_location=center;region.view_distance=extent*1.6
                region.view_rotation=Euler((1.2,0,.25),'XYZ').to_quaternion()
                region.view_perspective='ORTHO'
                space.clip_end=max(100,extent*20);space.shading.type='MATERIAL'
                space.overlay.show_floor=False;space.overlay.show_axis_x=False;space.overlay.show_axis_y=False
                if not bpy.app.background:
                    with bpy.context.temp_override(window=window,screen=window.screen,area=area):
                        space.show_region_ui=True
                area.tag_redraw()


class YZ_OT_action(bpy.types.Operator):
    bl_idname='yingzao.preview_action'
    bl_label='播放动作预览'
    bl_description='播放已制作的骨骼动作；这是预览，不执行新的模型生成'
    action:bpy.props.StringProperty()

    def execute(self,context):
        rig=owned_rig(context.scene);action=bpy.data.actions.get(self.action)
        if rig is None or action is None:return {'CANCELLED'}
        rig.animation_data.action=action;rig.animation_data.action_slot=action.slots[0]
        context.scene.frame_start=1;context.scene.frame_end=export_header(action,int(action.frame_range[1]))['frames'];context.scene.frame_set(1)
        context.scene['yingzao_preview']='动作预览 · '+self.action
        if not context.screen.is_animation_playing:bpy.ops.screen.animation_play()
        return {'FINISHED'}


class YZ_OT_focus(bpy.types.Operator):
    bl_idname='yingzao.focus_model'
    bl_label='聚焦模型'
    bl_description='聚焦模型并隐藏灯光、相机的辅助线框，不影响渲染或游戏导出'

    def execute(self,context):focus();return {'FINISHED'}


class YZ_PT_progress(bpy.types.Panel):
    bl_label='映造 · 实际制作'
    bl_idname='YZ_PT_production'
    bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='映造'

    def draw(self,context):
        layout=self.layout;scene=context.scene
        layout.label(text=scene.get('yingzao_stage','等待本机制作'),icon='TOOL_SETTINGS')
        layout.label(text='步骤来自真实执行回执')
        layout.operator('yingzao.focus_model',icon='VIEWZOOM')
        box=layout.box();box.label(text='观察顺序')
        box.label(text='1 网格：决定形状')
        box.label(text='2 材质：表面颜色与反光')
        if owned_rig(scene):
            box.label(text='3 UV、贴图与骨骼绑定')
            box.label(text='4 动作：待机 / 行走 / 攻击')
        if owned_rig(scene):
            box=layout.box();box.label(text='已制作动作 · 预览不等于终审通过')
            for name,label in [('idle','待机'),('walk','行走'),('attack','攻击'),('death','死亡')]:
                op=box.operator('yingzao.preview_action',text=label,icon='PLAY');op.action=name
            box.label(text=scene.get('yingzao_preview',''))
        elif scene.get('yingzao_done'):
            layout.label(text='本机制作与导出完成')
        layout.label(text='尚不代表游戏内验收通过')


def install():
    for cls in (YZ_OT_action,YZ_OT_focus,YZ_PT_progress):bpy.utils.register_class(cls)


def stage(folder,message,done=False):
    scene=bpy.context.scene;scene['yingzao_stage']=message;scene['yingzao_done']=done
    path=Path(folder)/'live-state.json';old=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'events':[]}
    old['events'].append(dict(message=message,at=time.time(),status='completed' if done else 'executing',
        objects=len(scene.objects),mesh_vertices=sum(len(o.data.vertices) for o in scene.objects if o.type=='MESH')))
    old.update(stage=message,done=done,at=time.time())
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(old,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(path)
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:area.tag_redraw()


def start(generator,folder,*,filename='MoltenRidge.blend',autoplay='walk'):
    """Each tick performs real authoring work; no recorded mouse motion or fake delays."""
    install();initialized=[False];pending=[None];captured=set()
    def capture(message):
        group=('geometry' if '网格' in message else 'material' if '材质' in message else
               'animation' if '关键帧' in message else 'complete' if '导出完成' in message else None)
        if group is None or group in captured:return
        captured.add(group);path=Path(folder)/('viewport-'+group+'.png')
        try:
            bpy.ops.screen.screenshot(filepath=str(path))
            state=Path(folder)/'live-state.json';value=json.loads(state.read_text(encoding='utf-8'))
            value.setdefault('viewport_captures',[]).append(dict(file=path.name,stage=message,at=time.time(),
                source='Blender screen.screenshot; actual window pixels'))
            temp=state.with_suffix('.tmp');temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(state)
        except Exception as exc:
            # A screenshot failure must not discard successful authoring/export.
            print('YINGZAO_VIEWPORT_CAPTURE_UNAVAILABLE '+str(exc),flush=True)
    def tick():
        try:
            if bpy.context.window is None or bpy.context.screen is None:return .2
            if not initialized[0]:focus();initialized[0]=True
            if pending[0]:capture(pending[0]);pending[0]=None
            message=next(generator);stage(folder,message);focus();pending[0]=message
            return .04
        except StopIteration:
            bpy.context.scene['yingzao_stage']='本机制作与导出完成'
            bpy.context.scene['yingzao_done']=True
            focus()
            if autoplay:bpy.context.scene['yingzao_preview']='动作预览 · '+autoplay
            bpy.ops.wm.save_as_mainfile(filepath=str(Path(folder)/filename))
            stage(folder,'本机制作与导出完成',True)
            capture('本机制作与导出完成')
            if autoplay and not bpy.context.screen.is_animation_playing:
                bpy.context.scene.frame_set(1);bpy.ops.screen.animation_play()
            return None
        except Exception as exc:
            stage(folder,'制作失败：'+str(exc)[:180]);raise
    bpy.app.timers.register(tick,first_interval=.5)
