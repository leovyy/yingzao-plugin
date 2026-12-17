"""Explain evidence and availability without paid probing or model-name guesses."""


def current_config(controller):
    """Resolve the selected assistant route in memory, without executing a task."""
    config=dict(controller.robot.config)
    from account_ui import account_ready
    source=controller.assistant_source()
    if source=='local':config.update(review_available=False,assistant_route='local')
    elif source=='auto' and account_ready(controller):config.update(review_available=True,assistant_route='chatgpt')
    elif controller.assistant_configuration_error():config['review_available']=False
    return config


def capability_rows(config,task=None):
    task=task or {};same=task.get('provider',{}).get('base_url')==config.get('base_url')
    same=same and task.get('models',{}).get('image')==config.get('models',{}).get('image')
    artifacts=task.get('artifacts',[]) if same else []
    generation=any(a.get('kind')=='generated' and not a.get('parent_id') for a in artifacts)
    edits=any(a.get('kind')=='generated' and a.get('parent_id') for a in artifacts)
    ready=config.get('live_available',False)
    assistant=config.get('review_available',False)
    route=config.get('assistant_route','api')
    assistant_text='ChatGPT账户' if route=='chatgpt' else '独立文字/看图API' if config.get('assistant_api') else '图片服务共用文字接口'
    return [
        ('图片生成','本任务已返回图片' if generation else '已配置，待实际任务验证' if ready else '未配置','需图片接口；模型目录可读取不代表生成一定可用'),
        ('图片修改','本任务已返回修改图' if edits else '待实际编辑验证' if ready else '未配置','需图片编辑接口；文生图可用不代表编辑可用'),
        ('圈选局部修改','本机选区合成','服务返回全图，本机仅替换选区内像素；不是服务端蒙版能力证明'),
        ('文字与看图',assistant_text if assistant else '尚未就绪','检查、AI定位和自动返工需要可用的视觉模型；文字能力不等于看图能力'),
        ('公开资料搜索','按所选文字服务执行' if assistant else '需要配置文字服务','Chat Completions路线不支持这里的内置搜索；不因缺少能力改用其他服务'),
        ('过程图片预览','已开启，待服务支持' if config.get('image_stream') else '未开启','无流式图片时仍显示阶段与耗时，不显示虚构百分比'),
        ('图片质量','服务声明：'+', '.join(config['supported_quality']) if config.get('supported_quality') else '服务默认','未声明的质量档位不能据模型名称推断'),
        ('比例与分辨率','发送具体像素尺寸','1K/2K/4K为本地尺寸档位，服务是否接受须按其文档或实际返回确认'),
        ('本机切图与抠图','离线处理','OpenCV、EfficientSAM、U2NetP、BiRefNet；不依赖看图API，也不保证无漏项')]


def show_capabilities(controller):
    import tkinter as tk
    from tkinter import ttk
    from window_presenter import present
    dialog=tk.Toplevel(controller.panel);dialog.withdraw();dialog.title('服务能力 · 配置与验证状态');dialog.geometry('790x650');dialog.minsize(650,500);dialog.transient(controller.panel)
    ttk.Label(dialog,text='哪些能用，哪些还需验证',font=('Microsoft YaHei UI',17,'bold'),padding=16).pack(anchor='w')
    ttk.Label(dialog,text='仅查看当前配置与选中任务的已有结果，不联网、不产生费用。',padding=(16,0,16,10)).pack(anchor='w')
    box=ttk.Frame(dialog);box.pack(fill='both',expand=True,padx=16)
    text=tk.Text(box,wrap='word',font=('Microsoft YaHei UI',10),padx=14,pady=10,spacing3=8,relief='flat',bg='white')
    scroll=ttk.Scrollbar(box,command=text.yview);scroll.pack(side='right',fill='y');text.configure(yscrollcommand=scroll.set);text.pack(fill='both',expand=True)
    text.tag_configure('title',foreground='#755b92',font=('Microsoft YaHei UI',11,'bold'),spacing1=8)
    for name,status,note in capability_rows(current_config(controller),controller.task):
        text.insert('end',name+' · '+status+'\n','title');text.insert('end',note+'\n')
    text.configure(state='disabled');ttk.Button(dialog,text='关闭',command=dialog.destroy).pack(pady=12);present(dialog,lambda:None)
    return dialog
