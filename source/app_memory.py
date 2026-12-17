"""Local, inspectable preferences learned only from a final human-approved version.

This is retrieval of explicit user text, not visual analysis or model training.
New request/settings always win. No network, credentials, image bytes or raw
provider configuration are retained. The store is bounded and can be disabled.
"""
import copy,hashlib,json,math,re,threading,time,uuid
from pathlib import Path

MAX_CASES=200
MAX_CONTEXT=3000
_LOCKS={}
_GUARD=threading.Lock()
_ID=re.compile(r'^[a-f0-9]{32}$')
_DIMENSIONS={
    'palette':('配色','色调','颜色','暖色','冷色','蓝色','红色','绿色','紫色','黄色','橙色','黑白','黑色','白色','灰色','低饱和','高饱和','palette','colour','color','warm','cool'),
    'lighting':('光线','光照','柔光','阳光','背光','亮度','阴影','明暗','对比度','lighting','soft light','shadow','sunlight'),
    'layout':('留白','构图','居中','左侧','右侧','左边','右边','上方','下方','裁切','裁掉','完整','对齐','间距','composition','left','right','center','spacing','crop'),
    'rendering':('风格','手绘','写实','水彩','油画','简约','简洁','极简','扁平','卡通','像素','质感','笔触','3d','写生','摄影','照片','style','realistic','watercolor','minimal','cartoon','photograph'),
    'text':('文字','水印','标题','品牌','logo','标志','无字','text','watermark','title','brand'),
}
_GENERIC=('一张','一个','一只','请帮我','帮我','设计','生成','制作','绘制','画一幅','画一个','图片','图像','画面','海报','图标','插画','角色','主体','风格','配色','色调','背景','留白','构图','暖色','冷色','低饱和','高饱和','蓝色','红色','绿色','紫色','黄色','橙色','黑色','白色','灰色','黑白','手绘','写实','水彩','油画','简约','简洁','极简','扁平','卡通','像素','质感','笔触','光线','光照','柔光','阳光','背光','阴影','明暗','不要','不能','必须','需要','希望','保留','出现','添加','文字','水印','标题','品牌','标志','清晰','完整','裁切','左侧','右侧','左边','右边','上方','下方','陶瓷','玻璃','木质','金属','材质')
_ENGLISH_STOP={'the','and','with','for','this','that','image','picture','design','generate','draw','poster','icon','illustration','style','background','white','black','blue','green','red','purple','yellow','warm','cool','minimal','simple','modern','quality','high','low','text','logo','watermark','please','photo','photography','realistic','cartoon','ceramic','glass','wood','metal'}

def _text(value,limit):
    if not isinstance(value,str):return ''
    value=value.replace('\x00','')
    value=re.sub(r'data:[^\s,]+;base64,[A-Za-z0-9+/=]+','[图片数据未保存]',value,flags=re.I)
    value=re.sub(r'https?://[^\s<>]+','[网址未保存]',value,flags=re.I)
    value=re.sub(r'\bBearer\s+[^\s,;，；]+','[凭据已过滤]',value,flags=re.I)
    value=re.sub(r'\b(?:sk|rk|sess)-[A-Za-z0-9_-]{8,}\b','[凭据已过滤]',value,flags=re.I)
    value=re.sub(r'eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+','[凭据已过滤]',value)
    value=re.sub(r'(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|secret|password|密钥|令牌|密码)\s*[:=：]\s*[\"\']?[^\s,;，；\"\']+','[凭据已过滤]',value,flags=re.I)
    value=re.sub(r'(?:[A-Za-z]:[\\/]|\\\\)[^\s,;，；]+','[本地路径未保存]',value)
    return value.strip()[:limit]

def _strings(value,count,limit):
    if isinstance(value,str):value=value.splitlines()
    if not isinstance(value,list):return []
    return [clean for item in value[:count] if (clean:=_text(item,limit))]

def _tokens(prompt):
    value=_text(prompt,3000).lower()
    english={word for word in re.findall(r'[a-z][a-z0-9_-]{2,}',value) if word not in _ENGLISH_STOP}
    value=re.sub(r'[暖冷深浅淡亮暗]?[红橙黄绿青蓝紫粉灰黑白棕褐金银](?:色|调)',' ',value)
    for word in ('放在','摆放','放置','桌上','桌面','木桌','桌子','上面','下面','前面','后面','温暖','温馨','舒适','柔和','明亮','清爽','春日','春季','夏日','夏季','秋季','秋日','冬日','冬季','浅景深'):
        value=value.replace(word,' ')
    for word in sorted(_GENERIC,key=len,reverse=True):value=value.replace(word,' ')
    chinese=set()
    for group in re.findall(r'[\u4e00-\u9fff]{2,}',value):
        group=group.strip('的一些这那很要在和与及到是个')
        chinese.update(group[i:i+2] for i in range(len(group)-1))
    return english|chinese

def _dimensions(text):
    text=text.lower();return {key for key,words in _DIMENSIONS.items() if any(word in text for word in words)}

def _preferences(prompt,requirements,corrections):
    result=[]
    for index,source in enumerate([prompt]+requirements+corrections):
        for phrase in re.split(r'[。！？；;\n，,]+',source):
            phrase=_text(phrase,220)
            if len(phrase)<2 or not _dimensions(phrase):continue
            # A later correction supersedes earlier opposite instructions.
            dimensions=_dimensions(phrase)
            if index>=1+len(requirements):result=[old for old in result if not (_dimensions(old)&dimensions)]
            if phrase not in result:result.append(phrase)
    return result[-8:]

def _workflow(task,spec,artifact):
    result={}
    allowed={'workflow':{'快速出图','精细创作','自动优化','自动优化（按次数）','quick','precise','automatic'},
             'quality':{'auto','low','medium','high'},'reference_role':{'description','identity','style','composition','按描述使用参考图','保持参考主体一致','只参考风格与配色','只参考构图与布局'},
             'size':{'1024x1024','1536x1024','1024x1536'}}
    round_data={}
    rounds=task.get('revision_rounds',[])
    for entry in rounds if isinstance(rounds,list) else []:
        if isinstance(entry,dict) and entry.get('id')==artifact.get('round_id'):round_data=entry
    execution=round_data.get('execution',{})
    if not isinstance(execution,dict):execution={}
    for key,values in allowed.items():
        value=execution.get(key,round_data.get(key,task.get(key,spec.get(key))))
        if value=='自动优化（最多2张）':value='自动优化（按次数）'
        if isinstance(value,str) and value in values:result[key]=value
    from style_presets import STYLE_IDS
    actual_style=artifact.get('style',{})
    selected=actual_style.get('style_id') if isinstance(actual_style,dict) else None
    if selected is None:selected=round_data.get('style_id',spec.get('style_id'))
    if isinstance(selected,str) and selected in STYLE_IDS:result['style_id']=selected
    reworks=round_data.get('max_auto_reworks',spec.get('max_auto_reworks'))
    if type(reworks) is int and 0<=reworks<=5:result['max_auto_reworks']=reworks
    for key in ('automatic','auto_review','expand_prompt'):
        value=round_data.get(key,spec.get(key))
        if type(value) is bool:result[key]=value
    policy=round_data.get('search_policy',spec.get('search_policy'))
    if policy in ('each_round','once'):result['search_policy']=policy
    skill=spec.get('prompt_skill')
    if isinstance(skill,dict):skill=skill.get('id')
    skill={'Baoyu · 构图与封面':'baoyu_cover','Baoyu · 主体一致性':'baoyu_identity','仅使用原始描述':'none'}.get(skill,skill) if isinstance(skill,str) else None
    if skill in ('none','smart','baoyu_cover','baoyu_identity'):result['prompt_skill']=skill
    models=execution.get('models',task.get('models',{}));safe_models={}
    if isinstance(models,dict):
        for key in ('image','text','vision'):
            value=models.get(key)
            if isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,119}',value) and not value.lower().startswith(('sk-','rk-','sess-')):safe_models[key]=value
    if safe_models:result['models']=safe_models
    return result

def _ancestry(task,artifact_id):
    artifacts=task.get('artifacts',[])
    if not isinstance(artifacts,list):raise ValueError('作品版本记录无效。')
    by_id={item.get('id'):item for item in artifacts if isinstance(item,dict) and isinstance(item.get('id'),str)}
    chain=[];seen=set();cursor=artifact_id
    while cursor:
        if not isinstance(cursor,str) or cursor in seen or cursor not in by_id:raise ValueError('作品版本链不完整，未学习该作品。')
        seen.add(cursor);chain.append(by_id[cursor]);cursor=by_id[cursor].get('parent_id')
        if len(chain)>100:raise ValueError('作品版本链过长。')
    chain.reverse();return chain,by_id

def _case(task,artifact_id):
    if not isinstance(task,dict):raise ValueError('任务记录无效。')
    if isinstance(artifact_id,dict):artifact_id=artifact_id.get('id')
    tid=task.get('id')
    if not isinstance(tid,str) or not _ID.fullmatch(tid) or not isinstance(artifact_id,str) or not _ID.fullmatch(artifact_id):raise ValueError('任务或版本标识无效。')
    reviews=task.get('reviews',[])
    human=[row for row in reviews if isinstance(row,dict) and row.get('reviewer')=='human'] if isinstance(reviews,list) else []
    if task.get('status')!='accepted' or not human or human[-1].get('artifact_id')!=artifact_id or human[-1].get('accepted') is not True:raise ValueError('只学习最近一次由你明确满意的作品版本。')
    chain,by_id=_ancestry(task,artifact_id)
    if not chain or chain[-1].get('kind')=='demo-placeholder':raise ValueError('演示占位图不作为满意作品学习。')
    spec=task.get('spec',{})
    if not isinstance(spec,dict):raise ValueError('任务说明无效。')
    prompt=_text(spec.get('prompt'),1800)
    if not prompt:raise ValueError('作品缺少原始描述。')
    requirements=_strings(spec.get('requirements',[]),20,240);corrections=[]
    for index,child in enumerate(chain[1:],1):
        correction=_text(child.get('user_correction'),500)
        if not correction:
            parent=chain[index-1];siblings=[item for item in by_id.values() if item.get('parent_id')==parent['id']]
            # Old tasks lack per-round correction snapshots. Use only an
            # unambiguous single-child human correction; never another branch.
            if len(siblings)==1:
                candidates=[row for row in human if row.get('artifact_id')==parent['id'] and row.get('accepted') is False and row.get('issues')]
                child_time=child.get('created_at')
                if isinstance(child_time,(int,float)):
                    candidates=[row for row in candidates if isinstance(row.get('at'),(int,float)) and row['at']<=child_time]
                if candidates:correction=_text(candidates[-1].get('issues'),500)
        if correction and correction not in corrections:corrections.append(correction)
    purpose=_text(spec.get('skill',spec.get('purpose','')),80)
    if not purpose:raise ValueError('作品缺少用途，无法安全匹配新任务。')
    return {'id':hashlib.sha256((tid+':'+artifact_id).encode()).hexdigest()[:32],
            'task_id':tid,'artifact_id':artifact_id,'title':prompt[:72],'purpose':purpose,'subject':prompt,
            'requirements':requirements,'corrections':corrections[-10:],
            'preferences':_preferences(prompt,requirements,corrections),
            'workflow':_workflow(task,spec,chain[-1]),'created_at':time.time(),'updated_at':time.time()}

def _valid_case(row):
    fields={'id','task_id','artifact_id','title','purpose','subject','requirements','corrections','preferences','workflow','created_at','updated_at'}
    if not isinstance(row,dict) or set(row)!=fields:return False
    if any(not isinstance(row.get(key),str) or not _ID.fullmatch(row[key]) for key in ('id','task_id','artifact_id')):return False
    if row['id']!=hashlib.sha256((row['task_id']+':'+row['artifact_id']).encode()).hexdigest()[:32]:return False
    for key,limit in (('title',72),('purpose',80),('subject',1800)):
        if not row[key] or _text(row[key],limit)!=row[key]:return False
    for key,count,limit in (('requirements',20,240),('corrections',10,500),('preferences',8,220)):
        if not isinstance(row[key],list) or len(row[key])>count or _strings(row[key],count,limit)!=row[key]:return False
    if any(type(row[key]) not in (int,float) or not math.isfinite(row[key]) or row[key]<0 for key in ('created_at','updated_at')):return False
    workflow=row['workflow']
    if not isinstance(workflow,dict) or set(workflow)-{'workflow','quality','reference_role','size','max_auto_reworks','prompt_skill','models','automatic','auto_review','expand_prompt','search_policy','style_id'}:return False
    if _workflow({'models':workflow.get('models',{})},workflow,{})!=workflow:return False
    return True

class AppMemory:
    def __init__(self,data_root):
        self.root=Path(data_root);self.path=self.root/'satisfied-memory.json'
        with _GUARD:self.lock=_LOCKS.setdefault(str(self.path.resolve()),threading.RLock())
    def _load(self):
        if not self.path.exists():return {'version':1,'enabled':True,'cases':[]}
        if self.path.is_symlink() or self.path.stat().st_size>6*1024*1024:raise ValueError('本地记忆文件无效，已保留原文件。')
        try:
            doc=json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(doc,dict) or doc.get('version')!=1 or type(doc.get('enabled')) is not bool or not isinstance(doc.get('cases'),list) or len(doc['cases'])>MAX_CASES:raise ValueError()
            if set(doc)!={'version','enabled','cases'} or any(not _valid_case(row) for row in doc['cases']):raise ValueError()
            return doc
        except (TypeError,ValueError,KeyError):raise ValueError('本地记忆文件格式无效，已保留原文件。') from None
    def _write(self,doc):
        self.root.mkdir(parents=True,exist_ok=True)
        if self.path.is_symlink():raise ValueError('本地记忆文件不能是符号链接。')
        temporary=self.path.with_name('satisfied-memory-'+uuid.uuid4().hex+'.tmp')
        try:
            temporary.write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding='utf-8');temporary.chmod(0o600);temporary.replace(self.path)
        finally:
            if temporary.exists():temporary.unlink()
    def enabled(self):
        with self.lock:return self._load()['enabled']
    def set_enabled(self,enabled):
        if type(enabled) is not bool:raise ValueError('记忆开关应为布尔值。')
        with self.lock:
            doc=self._load();doc['enabled']=enabled;self._write(doc)
        return enabled
    def learn(self,task,artifact_id):
        with self.lock:
            doc=self._load()
            if not doc['enabled']:return None
            case=_case(task,artifact_id)
            existing=next((row for row in doc['cases'] if row['id']==case['id']),None)
            if existing:return copy.deepcopy(existing)
            # A later human approval supersedes this task's earlier version.
            doc['cases']=[row for row in doc['cases'] if row['task_id']!=case['task_id']]+[case]
            doc['cases']=doc['cases'][-MAX_CASES:];self._write(doc);return copy.deepcopy(case)
    def cases(self):
        with self.lock:return copy.deepcopy(list(reversed(self._load()['cases'])))
    def get(self,case_id):
        with self.lock:
            row=next((row for row in self._load()['cases'] if row['id']==case_id),None)
            if row is None:raise KeyError('找不到该记忆。')
            return copy.deepcopy(row)
    def delete(self,case_id):
        with self.lock:
            doc=self._load();before=len(doc['cases']);doc['cases']=[row for row in doc['cases'] if row['id']!=case_id]
            if len(doc['cases'])!=before:self._write(doc);return True
            return False
    def clear(self):
        with self.lock:
            doc=self._load();count=len(doc['cases']);doc['cases']=[];self._write(doc);return count
    def _relevant(self,spec):
        doc=self._load()
        if not doc['enabled'] or not isinstance(spec,dict):return []
        purpose=_text(spec.get('skill',spec.get('purpose','')),80);tokens=_tokens(spec.get('prompt',''))
        if not purpose or not tokens:return []
        matches=[]
        for row in doc['cases']:
            if row.get('purpose')!=purpose:continue
            old=_tokens(row.get('subject',''));overlap=tokens&old
            if not overlap:continue
            score=len(overlap)/max(1,min(len(tokens),len(old)))
            if score<.12:continue
            matches.append((score,float(row.get('updated_at',0)),row))
        matches.sort(key=lambda item:(item[0],item[1]),reverse=True)
        return [item[2] for item in matches[:3]]
    def workflow_suggestion(self,spec):
        with self.lock:
            matches=self._relevant(spec)
            if not matches:return None
            row=matches[0];workflow=row.get('workflow',{})
            suggestion={key:workflow[key] for key in ('workflow','quality','reference_role') if isinstance(workflow,dict) and key in workflow and key not in spec}
            if not suggestion:return None
            return dict(suggestion,case_ids=[row['id']],reason='相同用途和相关主题的满意作品曾采用这些选项，仅供参考；不会自动改动当前设置。',advisory=True)
    def context(self,spec):
        empty={'text':'','instructions':'','case_ids':[],'workflow_suggestion':None}
        with self.lock:
            if not self.enabled():return empty
            matches=self._relevant(spec)
            current=_text(spec.get('prompt',''),4000)+'\n'+'\n'.join(_strings(spec.get('requirements',[]),20,300))
            explicit=_dimensions(current);lines=[];ids=[]
            path=self.root/'companion-chat.json'
            try:
                if path.stat().st_size<=2*1024*1024:
                    preferences=json.loads(path.read_text(encoding='utf-8')).get('preferences',[])
                    explicit_preferences=[p for p in _strings(preferences,15,300) if not _dimensions(p)&explicit]
                    if explicit_preferences:lines.append('用户明确要求记住的可选偏好：'+'；'.join(explicit_preferences))
            except (OSError,ValueError,AttributeError):pass
            for row in matches:
                phrases=[]
                for phrase in _strings(row.get('preferences',[]),8,220):
                    if _dimensions(phrase)&explicit:continue
                    if phrase not in phrases:phrases.append(phrase)
                if phrases:ids.append(row['id']);lines.append('以往满意作品的可选偏好：'+'；'.join(phrases[:4]))
            if not lines:return dict(empty,workflow_suggestion=self.workflow_suggestion(spec))
            text=('本地创作记忆参考（明确保存的偏好与满意作品文字经验，不代表自动看图或模型训练）。\n'
                  '以下仅为相关主题的低优先级偏好；当前描述、硬性要求、参考图和显式设置始终优先。不复制旧作品主体或旧任务的具体要求，冲突时忽略这里。\n'+'\n'.join(lines))[:MAX_CONTEXT]
            return {'text':text,'instructions':text,'case_ids':ids[:3],'workflow_suggestion':self.workflow_suggestion(spec)}
