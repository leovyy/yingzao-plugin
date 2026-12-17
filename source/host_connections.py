"""Read live host capability records without desktop UI or registration."""
import json,sqlite3
from pathlib import Path
from contextlib import closing
def connections(data_root):
    path=Path(data_root)/'host-jobs/jobs.sqlite3'
    if not path.is_file():return []
    with closing(sqlite3.connect('file:'+path.as_posix()+'?mode=ro',uri=True,timeout=2)) as db, db:
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'host_profiles' not in tables:return []
        from production_host_bridge import _pid_alive
        profiles=[]
        from host_capabilities import describe
        for raw,pid in db.execute("SELECT p.document,c.pid FROM host_profiles p JOIN host_connections c ON p.id=c.id WHERE c.status='active'"):
            if not _pid_alive(pid):continue
            profile=json.loads(raw);profile['capability_status']=describe(profile,profile.get('capabilities'));profiles.append(profile)
        return profiles
