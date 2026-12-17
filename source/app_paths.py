"""One data resolver for desktop, browser workbench and host MCP connections."""
import json,os,sys
from pathlib import Path

def application_root():
    return Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent

def _absolute(value):
    path=Path(value).expanduser()
    if not path.is_absolute():raise ValueError('映造数据目录需要绝对路径。')
    return path.resolve()

def has_data(path):
    if not path.is_dir():return False
    if any((path/name).exists() for name in ('projects','host-jobs','slicing','history.sqlite3','workspace.sqlite3','account-ledger.json','ledger.json','memory/memory.sqlite3','memory/aesthetics/cases.sqlite3')):return True
    import re
    return any(p.is_dir() and re.fullmatch('[a-f0-9]{32}',p.name) and (p/'task.json').is_file() for p in path.iterdir())

def data_root(explicit=None,*,install_root=None,environ=None):
    env=os.environ if environ is None else environ;install=Path(install_root or application_root())
    if explicit is not None:return _absolute(explicit)
    if env.get('YINGZAO_DATA_ROOT'):return _absolute(env['YINGZAO_DATA_ROOT'])
    registry=Path(env.get('LOCALAPPDATA') or Path.home()/'AppData/Local')/'YingzaoPlugin/install.json'
    if registry.is_file():
        if registry.stat().st_size>16384:raise ValueError('插件数据目录登记过大。')
        settings=json.loads(registry.read_text(encoding='utf-8-sig'))
        if settings.get('data_root'):return _absolute(settings['data_root'])
    local=Path(env.get('LOCALAPPDATA') or Path.home()/'AppData/Local')/'Yingzao'
    for config in (install/'app-settings.json',local/'app-settings.json'):
        if config.is_file():
            if config.stat().st_size>16384:raise ValueError('映造目录设置过大，请检查本机设置。')
            value=json.loads(config.read_text(encoding='utf-8-sig'))
            if value.get('data_directory'):return _absolute(value['data_directory'])
    # Existing app data wins; never move it or create a competing empty library.
    for path in (install/'data',local/'data',local/'plugin-data'):
        if has_data(path):return path.resolve()
    return (local.parent/'YingzaoPlugin/data').resolve()
