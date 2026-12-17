"""Local diagnostic hints, not ground-truth quality or automatic acceptance."""
import numpy as np


def inspect_mask(image,mask):
    if mask.size!=image.size:raise ValueError('蒙版与素材尺寸不一致。')
    sample=mask.convert('L').copy();sample.thumbnail((768,768));pixels=np.asarray(sample);solid=pixels>127
    coverage=float(np.mean(solid));warnings=[]
    if coverage<.002:warnings.append('前景几乎为空，可能误删主体')
    if coverage>.985:warnings.append('几乎整框不透明，可能仍包含背景')
    border=np.concatenate((solid[0],solid[-1],solid[:,0],solid[:,-1]))
    if float(np.mean(border))>.20:warnings.append('主体贴住裁切边缘，可能不完整；建议扩大范围')
    import cv2
    count,_,stats,_=cv2.connectedComponentsWithStats(solid.astype('uint8'),8)
    areas=stats[1:,cv2.CC_STAT_AREA];tiny=int(np.sum(areas<=max(2,solid.size*.0001)))
    if tiny>=8:warnings.append('存在较多细碎像素，请检查杂点；断开笔画也可能是有效内容')
    from cutout_engine import flat_icon_mask
    reference=flat_icon_mask(image)
    if reference is not None:
        expected=np.asarray(reference.resize(sample.size))>127
        union=int(np.sum(expected|solid));mismatch=float(np.sum(expected^solid)/max(1,union))
        if mismatch>.12:warnings.append('与单色图标轮廓差异较大，请检查残留背景或缺失部件')
    return {'coverage':round(coverage,4),'components':count-1,'warnings':warnings,
            'status':'needs_attention' if warnings else 'needs_human_review',
            'summary':'；'.join(warnings) if warnings else '未发现明显空图、整框背景或裁边问题；仍需目视检查细节'}
