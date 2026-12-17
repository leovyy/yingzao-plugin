"""Honest contact sheet for human review, including missing/problem assets."""
from PIL import Image, ImageDraw, ImageFont
import uuid
from production_engine import selected_version


def overview(store, pid, *, include_ids=False, asset_ids=None):
    project=store.get(pid)
    if asset_ids is not None:
        selected={row['id']:row for row in project['assets']}
        if any(ident not in selected for ident in asset_ids):raise ValueError('总览引用了不存在的素材。')
        project['assets']=[selected[ident] for ident in asset_ids]
    if not project['assets']:raise ValueError('先生成素材清单。')
    width,cell_w,cell_h,columns=1280,320,(310 if include_ids else 290),4
    image=Image.new('RGB',(width,80+((len(project['assets'])+columns-1)//columns)*cell_h),'#f0f2f8')
    draw=ImageDraw.Draw(image)
    try:font=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',18)
    except OSError:font=ImageFont.load_default()
    try:id_font=ImageFont.truetype('C:/Windows/Fonts/consola.ttf',12)
    except OSError:id_font=ImageFont.load_default()
    draw.text((22,20),project['title']+' · 素材总览（非实际游戏界面布局）',font=font,fill='#25334b')
    for index,asset in enumerate(project['assets']):
        x,y=(index%columns)*cell_w+12,80+(index//columns)*cell_h
        draw.rounded_rectangle((x,y,x+296,y+(292 if include_ids else 270)),radius=12,fill='white')
        version=selected_version(asset)
        if version and not version.get('demo'):
            with Image.open(store.file(pid,version['file'] if include_ids else version.get('thumbnail',version['file']))) as picture:
                rgba=picture.convert('RGBA');rgba.thumbnail((272,200))
                image.paste(rgba,(x+(296-rgba.width)//2,y+8+(200-rgba.height)//2),rgba)
        else:draw.text((x+70,y+95),'演示占位' if version else '尚未生成',font=font,fill='#7a879c')
        draw.text((x+12,y+218),asset['name'][:16],font=font,fill='#25334b')
        label='已验收锁定' if asset['locked'] else ('需要处理' if asset['state']=='issue' else '待验收')
        draw.text((x+12,y+245),label+' · '+asset.get('delivery_size',asset['size']),font=font,fill='#617089')
        if include_ids:draw.text((x+12,y+272),asset['id'],font=id_font,fill='#526079')
    relative='previews/overview-'+uuid.uuid4().hex+'.png'
    target=store.file(pid,relative);target.parent.mkdir(parents=True,exist_ok=True);image.save(target)
    return target
