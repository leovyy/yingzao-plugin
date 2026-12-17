"""Event-driven action phases; idle variations never imply productive work."""
import random,time
PHASES={'prepare':'预备','work':'处理中','finish':'完成','error':'需要查看'}

def zone(x,y):
    if -90<=x<270 and 178<=y<238:
        return ('feed','compress','slice','erase')[min(3,int((x+90)//90))]
    if -120<=x<300 and -24<=y<178:return 'feed'
    return None

class MotionState:
    def __init__(self,clock=time.monotonic,rng=None):
        self.clock=clock;self.rng=rng or random.Random();self.seen=set();self.finished=None;self.until=0;self.next_idle=clock()+self.rng.uniform(12,22);self.idle='idle';self.idle_until=0
        self.reply_id=None;self.reply_until=0
    def update(self,rows,hover=None,paused=False,focus_project=None,focus_job=None,*,conversation=None):
        now=self.clock()
        if paused:return dict(clip='idle',phase='idle',label='丫丫在这里',loop=False)
        if hover:return dict(clip=hover,phase='prepare',label={'feed':'松开喂给丫丫','compress':'松开压缩图片','slice':'松开切出控件','erase':'松开去除白底'}[hover],loop=False)
        if conversation and conversation['phase']=='typing':
            self.reply_until=0
            return dict(clip='idle',phase='typing',label=conversation['label'],loop=True,job_id=conversation['id'])
        if conversation and conversation['phase']=='reply':
            ident=conversation['id']
            if ident!=self.reply_id:
                self.reply_id=ident
                self.reply_until=now+2.4 if 0<=time.time()-conversation['created_at']<8 else 0
            if now<self.reply_until:
                return dict(clip='idle',phase='reply',label='新回复已送达',loop=True,job_id=ident)
        target=focus_job or getattr(self,'focus_id',None)
        for row in reversed(rows):
            receipt=(row['id'],row.get('attempt',1))
            if receipt in self.seen or row['status'] not in ('completed','failed','needs_attention','cancelled'):continue
            self.seen.add(receipt)
            if row['id']!=target:continue
            if time.time()-row.get('finished_at',0)<8:
                self.finished=dict(clip=('success' if row['action']=='work' else row['action']) if row['status']=='completed' else 'error',phase='finish' if row['status']=='completed' else 'error',label='已收藏 · 双击查看' if row['action']=='feed' and row['status']=='completed' else row['message'],loop=False,job_id=row['id']);self.until=now+3
        if self.finished and now<self.until:return self.finished
        waiting_focus=next((r for r in rows if r['id']==focus_job and r['status']=='queued'),None)
        if waiting_focus and not any(r['status']=='running' for r in rows):
            return dict(clip='idle' if waiting_focus['action']=='work' else waiting_focus['action'],phase='prepare',label=waiting_focus['message'],loop=False,job_id=waiting_focus['id'])
        active_rows=[r for r in rows if r['status']=='running']
        active=next((r for r in active_rows if r['id']==focus_job),None) or next((r for r in active_rows if r.get('project_id')==focus_project and focus_project),None) or next((r for r in active_rows if r['id']==getattr(self,'focus_id',None)),None) or (min(active_rows,key=lambda r:r['created_at']) if active_rows else None)
        if active:self.focus_id=active['id']
        if active:return dict(clip='search' if active.get('stage')=='fetch' else 'working' if active['action']=='work' else active['action'],phase='work',label=active['message'],loop=True,job_id=active['id'])
        queued=next((r for r in rows if r['status']=='queued'),None)
        if queued:return dict(clip='idle' if queued['action']=='work' else queued['action'],phase='prepare',label='已排队 · '+queued['title'],loop=False,job_id=queued['id'])
        if now>=self.next_idle:
            self.idle=self.rng.choice([s for s in ('idle_read','idle_hat','idle_stretch','idle_look') if s!=self.idle]);self.idle_until=now+3.2;self.next_idle=now+self.rng.uniform(18,35)
        return dict(clip=self.idle if now<self.idle_until else 'idle',phase='idle',label='丫丫 · 拖图给我，双击聊聊',loop=now>=self.idle_until)

def indices(clip,phase,count):
    if clip not in ('feed','compress','slice','erase','draw','search'):return list(range(count))
    if phase=='prepare':return list(range(min(2,count)))
    if phase=='work':return list(range(2,max(3,count-2)))
    return list(range(max(0,count-2),count))
