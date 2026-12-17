"""Structured visual direction for composed image nodes."""

FIELDS = ('subject', 'composition', 'light', 'lettering', 'constraints', 'regions')
REGION_FIELDS = ('name', 'box', 'structure', 'finish', 'detail')
DETAIL_LEVELS = ('focal', 'support', 'quiet')


def schema():
    def fields(names, properties):
        return dict(type='object', properties=properties, required=list(names), additionalProperties=False)

    def text_field(description, limit):
        return dict(type='string', minLength=1, maxLength=limit, description=description)

    region = fields(REGION_FIELDS, dict(
        name=text_field('唯一分区名', 600),
        box=dict(type='array', items=dict(type='number', minimum=0, maximum=1),
                 minItems=4, maxItems=4, description='以原画左上为原点，依次填写 [左, 上, 右, 下]，宽高须大于 0。'),
        structure=text_field('分区内可见的结构', 600),
        finish=text_field('分区材质和表面表现', 600),
        detail=dict(type='string', enum=list(DETAIL_LEVELS), description='focal 为焦点，support 为辅助，quiet 为低干扰。'),
    ))
    return fields(FIELDS, dict(
        subject=text_field('主体与叙事', 1200), composition=text_field('镜头与版式', 1200),
        light=text_field('光源与色彩', 1200), lettering=text_field('原样题字，无题字时填“无题字”。', 1200),
        constraints=text_field('硬约束和禁止项', 1200),
        regions=dict(type='array', items=region, minItems=2, maxItems=8,
                     description='至少包含一个 focal 分区和一个 quiet 分区。'),
    ))


def _validate_fields(value, expected, path):
    if not isinstance(value, dict):
        raise ValueError(f'{path} 须为对象，字段为 ' + ', '.join(expected) + '。')
    missing = set(expected) - value.keys()
    extra = value.keys() - set(expected)
    issues = []
    if missing:
        issues.append('缺少 ' + ', '.join(sorted(missing)))
    if extra:
        issues.append('不支持 ' + ', '.join(sorted(map(str, extra))))
    if issues:
        raise ValueError(f'{path} 字段有误（' + '；'.join(issues) + '）。应填写 ' + ', '.join(expected) + '。')


def validate(brief):
    _validate_fields(brief, FIELDS, '画面说明 visual_brief')
    for key in FIELDS[:-1]:
        if not isinstance(brief[key], str) or not brief[key].strip() or len(brief[key]) > 1200:
            raise ValueError(f'画面说明 visual_brief.{key} 须为 1～1200 字符的非空字符串。')
    regions = brief['regions']
    if not isinstance(regions, list) or not 2 <= len(regions) <= 8:
        raise ValueError('画面说明 visual_brief.regions 须为包含 2～8 个可见分区的数组。')
    detail = set()
    names = set()
    for index, region in enumerate(regions):
        path = f'visual_brief.regions[{index}]'
        _validate_fields(region, REGION_FIELDS, path)
        for key in ('name', 'structure', 'finish'):
            if not isinstance(region[key], str) or not region[key].strip() or len(region[key]) > 600:
                raise ValueError(f'{path}.{key} 须为 1～600 字符的非空字符串。')
        if region['name'] in names:
            raise ValueError(f'{path}.name 须为唯一分区名。')
        if region['detail'] not in DETAIL_LEVELS:
            raise ValueError(f'{path}.detail 须为 focal、support 或 quiet。')
        names.add(region['name'])
        detail.add(region['detail'])
        box = region['box']
        if (not isinstance(box, list) or len(box) != 4 or
                any(type(n) not in (int, float) for n in box) or
                not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1)):
            raise ValueError(f'{path}.box 须为归一化坐标 [左, 上, 右, 下]，每项在 0～1 且宽高大于 0。')
    if not {'focal','quiet'} <= detail:
        raise ValueError('画面分区至少包含一个精细焦点和一个低干扰区域。')


def render(brief):
    labels = dict(subject='主体与叙事', composition='镜头与版式', light='光源与色彩',
                  lettering='准确题字', constraints='硬约束')
    rows = [f'{labels[k]}：{brief[k]}' for k in FIELDS[:-1]]
    tiers = dict(focal='精细焦点', support='清楚的辅助结构', quiet='低对比的大色面')
    rows.append('按区域分配细节，坐标以画幅左上为原点：')
    for region in brief['regions']:
        rows.append(f"- {region['name']} {region['box']}，{tiers[region['detail']]}。"
                    f"{region['structure']}。{region['finish']}。")
    return '\n'.join(rows)

