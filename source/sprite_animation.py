"""Bounded local sprite-transform animation; no arbitrary script execution."""
import hashlib
import json
import math
from pathlib import Path
import time
import uuid

DEFAULT = dict(canvas=[512, 512], fps=24, frames=24, loop=True, motion="pulse",
               pivot=[0.5, 0.5], scale_start=0.7, scale_end=1.0,
               rotation=0.0, blend_mode="alpha")
MOTIONS = {"pulse": "循环呼吸", "rotate": "持续旋转", "burst": "扩散消散"}


def contract(value=None):
    if value is None:
        value = {}
    if not isinstance(value, dict) or set(value) - set(DEFAULT):
        raise ValueError("特效时序只接受已声明的参数，不执行脚本。")
    c = {**DEFAULT, **value}
    canvas, pivot = c["canvas"], c["pivot"]
    if (not isinstance(canvas, (list, tuple)) or len(canvas) != 2
            or any(type(n) is not int or not 32 <= n <= 1024 for n in canvas)):
        raise ValueError("特效画布宽高须为32～1024像素。")
    if type(c["fps"]) is not int or not 1 <= c["fps"] <= 60:
        raise ValueError("特效帧率须为1～60 FPS。")
    if type(c["frames"]) is not int or not 2 <= c["frames"] <= 120:
        raise ValueError("特效须有2～120帧；静态图不能当作动画。")
    if canvas[0] * canvas[1] * c["frames"] > 64 * 1024 * 1024:
        raise ValueError("本机序列总像素超过64M，请减小画布或帧数。")
    if (type(c["loop"]) is not bool or c["motion"] not in MOTIONS
            or c["blend_mode"] not in ("alpha", "additive", "premultiplied")):
        raise ValueError("特效循环、运动或混合方式无效。")
    if c["motion"] == "burst" and c["loop"]:
        raise ValueError("扩散消散为一次播放；循环会出现跳变，请关闭循环或选择呼吸／旋转。")
    if (not isinstance(pivot, (list, tuple)) or len(pivot) != 2
            or any(type(n) not in (int, float) or not math.isfinite(n) or not 0 <= n <= 1 for n in pivot)):
        raise ValueError("锚点须为0～1的归一化坐标。")
    for key in ("scale_start", "scale_end", "rotation"):
        n = c[key]
        if type(n) not in (int, float) or not math.isfinite(n):
            raise ValueError("特效缩放／旋转必须为有限数值。")
    if not 0.05 <= c["scale_start"] <= c["scale_end"] <= 1 or abs(c["rotation"]) > 3600:
        raise ValueError("缩放须满足0.05≤起始≤结束≤1；附加旋转不超过3600度。")
    if c["motion"] == "pulse" and c["scale_start"] == c["scale_end"] and not c["rotation"]:
        raise ValueError("呼吸的起止比例相同，不能产出真实运动。")
    c["canvas"], c["pivot"] = list(canvas), list(pivot)
    return c


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def render(source, parent, spec, *, on_progress=None):
    """Keep the source, write an immutable candidate, then verify it before return."""
    from PIL import Image
    c = contract(spec)
    source, parent = Path(source), Path(parent)
    with Image.open(source) as im:
        im.load()
        sprite = im.convert("RGBA")
    additive = c['blend_mode']=='additive'
    if additive and sprite.getchannel('A').getextrema() != (255,255):
        raise ValueError('加法贴图须为明确的不透明RGB设计，不混用已抠图结果。')
    if not additive and sprite.getchannel("A").getextrema()[0] == 255:
        raise ValueError("特效设计仍有不透明背景；先生成／导入真实透明素材，不能按背景颜色抠图。")
    bbox = (0,0,sprite.width,sprite.height) if additive else sprite.getchannel("A").getbbox()
    if bbox is None:
        raise ValueError("特效设计完全透明。")
    sprite = sprite.crop(bbox)
    folder = parent / uuid.uuid4().hex
    folder.mkdir(parents=True, exist_ok=False)
    width, height = c["canvas"]
    base = min(width / sprite.width, height / sprite.height) * 0.68
    durations = [round((i + 1) * 1000 / c["fps"]) - round(i * 1000 / c["fps"])
                 for i in range(c["frames"])]
    manifest = dict(schema=1, renderer="sprite-transform-v1", contract=c,
                    source_sha256=sha(source), duration_seconds=c["frames"] / c["fps"],
                    pixel_semantics=("opaque RGBA; RGB is additive emitted light, black is neutral" if additive
                                     else "straight-alpha RGBA; blend_mode is target playback metadata"),
                    notes=["二维贴图变换动画；不是粒子仿真、骨骼动画或引擎特效。",
                           "锚点为画布坐标；各帧保持相同画布。68%安全区不保证极端锚点不裁切，请检查。"],
                    frames=[], files={}, created_at=time.time())
    frames = []
    def notify(stage,completed=0):
        if on_progress:on_progress(dict(stage=stage,completed=completed,total=c['frames'],
            folder=str(folder),frames=list(manifest['frames']),status='running',updated_at=time.time()))
    try:
        notify('animation_prepare')
        for i in range(c["frames"]):
            t = i / c["frames"] if c["loop"] else i / (c["frames"] - 1)
            wave = (1 - math.cos(2 * math.pi * t)) / 2
            progress = wave if c["loop"] or c["motion"] == "pulse" else t
            scale = c["scale_start"] + (c["scale_end"] - c["scale_start"]) * progress
            angle = 360 * t if c["motion"] == "rotate" else c["rotation"] * (wave if c["loop"] else t)
            scaled = sprite.resize((max(1, round(sprite.width * base * scale)),
                                    max(1, round(sprite.height * base * scale))), Image.Resampling.LANCZOS)
            rotated = scaled.rotate(angle, Image.Resampling.BICUBIC, expand=True)
            if additive:
                # RGB carries emitted light. Black remains the additive neutral;
                # never infer an alpha mask from a color or remove a background.
                from PIL import ImageEnhance
                rgb=Image.new('RGB',rotated.size,(0,0,0));rgb.paste(rotated,mask=rotated.getchannel('A'))
                if c['motion']=='burst':rgb=ImageEnhance.Brightness(rgb).enhance(1-t)
                rotated=rgb.convert('RGBA')
            elif c["motion"] == "burst":
                rotated.putalpha(rotated.getchannel("A").point(lambda a: round(a * (1 - t))))
            frame = Image.new("RGBA", (width, height), (0,0,0,255) if additive else (0,0,0,0))
            frame.alpha_composite(rotated, (round(width * c["pivot"][0] - rotated.width / 2),
                                           round(height * c["pivot"][1] - rotated.height / 2)))
            name = f"frame-{i:04d}.png"
            frame.save(folder / name)
            manifest["frames"].append(dict(index=i, file=name, sha256=sha(folder / name),
                                           duration_ms=durations[i], time_seconds=i / c["fps"]))
            frames.append(frame)
            notify('animation_frames',i+1)
        if len({hashlib.sha256(frame.tobytes()).hexdigest() for frame in frames}) < 2:
            raise ValueError("当前素材和时序没有产生可见运动，请调整设计或运动参数。")
        preview = folder / "preview.webp"
        notify('animation_preview',c['frames'])
        options = dict(save_all=True, append_images=frames[1:], duration=durations, lossless=True,
                       exact=True, method=2)
        if c["loop"]:
            options["loop"] = 0
        else:
            options["loop"] = 1
        frames[0].save(preview, **options)
        columns = min(math.ceil(math.sqrt(c["frames"])), 8192 // width)
        notify('animation_atlas',c['frames'])
        rows = math.ceil(c["frames"] / columns)
        atlas = Image.new("RGBA", (columns * width, rows * height))
        for i, frame in enumerate(frames):
            atlas.paste(frame, ((i % columns) * width, (i // columns) * height))
        atlas.save(folder / "atlas.png")
        manifest["atlas"] = dict(file="atlas.png", columns=columns, rows=rows,
                                 rectangles=[[i % columns * width, i // columns * height, width, height]
                                             for i in range(c["frames"])])
        manifest["files"] = {name: sha(folder / name) for name in ("preview.webp", "atlas.png")}
        (folder / "animation.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        notify('animation_validate',c['frames'])
        inspect(folder)
        notify('animation_completed',c['frames'])
        return folder
    finally:
        for frame in frames:
            frame.close()


def inspect(folder):
    from PIL import Image
    folder = Path(folder).resolve()
    manifest = json.loads((folder / "animation.json").read_text(encoding="utf-8"))
    if manifest.get('renderer')=='blender-particles-v1':
        from blender_particle_backend import animation_contract
        c=animation_contract(manifest['contract'])
    else:
        c = contract(manifest["contract"])
    entries = manifest["frames"]
    if (len(entries) != c["frames"] or [e["index"] for e in entries] != list(range(c["frames"]))
            or not math.isclose(manifest["duration_seconds"], c["frames"] / c["fps"], abs_tol=1e-9)):
        raise ValueError("特效帧清单或时长不完整。")
    hashes, rgba_hashes = [], set()
    def file(name):
        p = (folder / name).resolve()
        if p.parent != folder or not p.is_file():
            raise ValueError("特效文件缺失或路径越界。")
        return p
    for i, entry in enumerate(entries):
        p = file(entry["file"])
        if sha(p) != entry["sha256"]:
            raise ValueError("特效帧在制作后已修改。")
        if entry["duration_ms"] != round((i+1)*1000/c["fps"]) - round(i*1000/c["fps"]):
            raise ValueError("特效播放时长已改变。")
        with Image.open(p) as image:
            image.load()
            if image.size != tuple(c["canvas"]) or image.mode != "RGBA":
                raise ValueError("特效帧尺寸或透明通道不符。")
            if c['blend_mode']=='additive' and image.getchannel('A').getextrema()!=(255,255):
                raise ValueError('加法特效帧不应包含抠图透明通道。')
            rgba_hashes.add(hashlib.sha256(image.tobytes()).hexdigest())
        hashes.append(entry["sha256"])
    if len(rgba_hashes) < 2:
        raise ValueError("静态帧不能冒充特效动画。")
    for name, expected in manifest["files"].items():
        if sha(file(name)) != expected:
            raise ValueError("特效图集／预览在制作后已修改。")
    from PIL import ImageSequence
    with Image.open(file("preview.webp")) as preview:
        if getattr(preview, "n_frames", 1) != c['frames']:
            raise ValueError("特效预览帧数不完整。")
        if preview.info.get('loop')!=(0 if c['loop'] else 1):raise ValueError('特效预览循环方式不符。')
        for index,view in enumerate(ImageSequence.Iterator(preview)):
            actual=view.convert('RGBA');actual.load()
            if round(view.info.get('duration',0))!=entries[index]['duration_ms']:raise ValueError('特效预览帧时长不符。')
            with Image.open(file(entries[index]['file'])) as original:
                expected=original.convert('RGBA')
                # Exact visible pixels and alpha; encoders may discard hidden RGB.
                import numpy as np
                a=np.array(actual);e=np.array(expected);visible=e[:,:,3]>0
                if not np.array_equal(a[:,:,3],e[:,:,3]) or not np.array_equal(a[:,:,:3][visible],e[:,:,:3][visible]):
                    raise ValueError('特效预览与实际序列可见像素不一致。')
    atlas_spec=manifest['atlas']
    with Image.open(file(atlas_spec['file'])) as raw:
        atlas=raw.convert('RGBA')
        if len(atlas_spec['rectangles'])!=c['frames']:raise ValueError('图集坐标不完整。')
        for entry,rect in zip(entries,atlas_spec['rectangles']):
            x,y,w,h=rect
            if [w,h]!=c['canvas'] or x<0 or y<0 or x+w>atlas.width or y+h>atlas.height:raise ValueError('图集坐标越界。')
            with Image.open(file(entry['file'])) as original:
                if atlas.crop((x,y,x+w,y+h)).tobytes()!=original.convert('RGBA').tobytes():raise ValueError('图集回切像素不一致。')
    return manifest
