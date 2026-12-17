"""User-controlled complete-asset grouping with reversible member snapshots."""
import copy


def merge(rows,indices):
    indices=sorted(set(indices))
    if len(indices)<2:raise ValueError('按 Ctrl 多选至少两个素材，再合并。')
    if any(type(i)!=int or not 0<=i<len(rows) for i in indices):raise ValueError('素材选择已变化，请重新选择。')
    selected=[copy.deepcopy(rows[i]) for i in indices]
    members=[]
    for row in selected:members.extend(copy.deepcopy(row.get('group_members') or [row]))
    if len(members)>300:raise ValueError('一次完整素材最多合并300个部件。')
    if any(r.get('locked') for r in selected):raise ValueError('包含锁定素材，请先解锁再合并。')
    if any(r.get('locked') for r in members):raise ValueError('包含锁定素材，请先解锁再合并。')
    box=[min(r['box'][0] for r in selected),min(r['box'][1] for r in selected),max(r['box'][2] for r in selected),max(r['box'][3] for r in selected)]
    grouped={'name':members[0]['name']+'（完整素材）','box':box,'kind':members[0].get('kind','icon'),
             'element_type':members[0].get('element_type',members[0].get('kind','icon')),
             'enabled':True,'source':'manual','group_members':members,'group_box':box[:],'grouping':'manual_complete','reviewed':False}
    result=[]
    for i,row in enumerate(rows):
        if i==indices[0]:result.append(grouped)
        elif i not in indices:result.append(copy.deepcopy(row))
    return result,indices[0]


def split(rows,index):
    if type(index)!=int or not 0<=index<len(rows):raise ValueError('先选中合并后的素材。')
    row=rows[index]
    if row.get('locked'):raise ValueError('请先解锁再拆分。')
    members=row.get('group_members')
    if not isinstance(members,list) or len(members)<2:raise ValueError('此素材没有合并记录。可用“拖框补漏项”手工划分。')
    if row.get('group_box',row['box'])!=row['box']:raise ValueError('合并后的范围已改变，请先撤销范围修改再拆回原部件。')
    return copy.deepcopy(rows[:index]+members+rows[index+1:]),index


def member_metadata(row,size):
    """Persist bounded original member geometry, without nested groups or mask blobs."""
    from design_slicer import region,element_type
    members=row.get('group_members')
    if members is None:return {}
    if not isinstance(members,list) or not 2<=len(members)<=300:raise ValueError('合并部件记录无效。')
    result=[]
    for item in members:
        if not isinstance(item,dict):raise ValueError('合并部件记录无效。')
        value=region(item.get('name'),item.get('box'),size);value.update(kind=element_type(item),source='manual');result.append(value)
    box=region('合并范围',row.get('group_box',row['box']),size)['box']
    return {'group_members':result,'group_box':box,'grouping':'manual_complete'}
