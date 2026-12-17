"""Continue independent local items after known failures; never retry a job."""


def run_items(runner, pid, aids, operation):
    from errors import ProviderError
    from production_tools import ToolUncertain
    if not isinstance(aids,(list,tuple)) or not aids or len(set(aids))!=len(aids):
        raise ValueError("请选择不重复的制作对象。")
    project=runner.store.get(pid)
    for aid in aids:runner.store.asset(project,aid)
    failures=[]
    for aid in aids:
        if not runner.guard(pid):break
        try:
            operation(runner,pid,[aid])
        except ToolUncertain:
            raise
        except ProviderError as exc:
            if exc.outcome=="unknown" or exc.code=="project_budget":raise
            failures.append((aid,str(exc)))
        except (ValueError,OSError) as exc:
            failures.append((aid,str(exc)))
    if failures:
        names={a["id"]:a["name"] for a in project["assets"]}
        raise ValueError("本轮部分对象未完成；其他已保存候选保留。"+
                         "；".join(names[aid]+"："+message for aid,message in failures))
