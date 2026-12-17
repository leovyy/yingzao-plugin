"""Synthetic source receipts for isolated tests; never claims live web access."""
def sources():
    return [dict(url='https://example.org/synthetic-design-reference',
                 title='Synthetic research fixture',
                 finding='Synthetic observation for admission tests; no web request executed.')]


def visual(mode='new'):
    return dict(mode=mode,theme='帝王权柄',symbols=['盘龙','玉玺'],
                composition='盘龙从左上绕过文字，玉玺作为右下收尾',hierarchy='文字为主、龙头次之、印章为辅',
                differentiation='与前稿左右双龙不同，使用不对称环抱轮廓',
                revision_reason='前稿对称堆砌，需要重组轮廓',structural_change='撤去双侧外框，重排龙与文字关系',
                web_choices=[dict(url=sources()[0]['url'],feature='合成案例的轮廓关系',use=True,reason='用于验证资料进入真实提示词')])


def researched_prepare(original):
    """Prepare complete synthetic inputs for routing tests, without bypassing gates."""
    # 保持测试夹具与宿主实际传递的策略一致。
    def prepare(app,requirement,kind='auto',project_id=None,*,research='auto'):
        from workflow_context import search,design
        from creative_research import is_title
        row=original(app,requirement,kind,project_id,research=research)
        search(app,row['id'],'Synthetic routing fixture',sources())
        plan=dict(intent='Synthetic routing test',choices=[],preserve=[],avoid=['real model calls'])
        if is_title(requirement):plan['visual_design']=visual()
        return design(app,row['id'],plan)
    return prepare
