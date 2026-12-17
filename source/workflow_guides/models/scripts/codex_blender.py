"""Host-invoked controlled application adapter; never an autonomous worker."""
import argparse,json,sys
from pathlib import Path

def main():
    p=argparse.ArgumentParser();p.add_argument('--runtime',required=True);p.add_argument('--workspace',required=True)
    p.add_argument('--action',choices=['connect','submit','wait'],required=True);p.add_argument('--executable');p.add_argument('--command');p.add_argument('--id')
    args=p.parse_args();runtime=Path(args.runtime).resolve();workspace=Path(args.workspace).resolve()
    if not runtime.is_dir() or not workspace.is_dir():p.error('Runtime and existing owned task directory required')
    sys.path.insert(0,str(runtime))
    from blender_persistent_session import connect,submit,wait
    if args.action=='connect':
        if not args.executable:p.error('Explicit Blender executable required')
        root,session=connect(workspace,args.executable);print(json.dumps(dict(root=str(root),session=session)));return
    root=workspace/'models/_live-session'
    if args.action=='submit':
        if not args.command:p.error('Command JSON required')
        command=json.loads(Path(args.command).read_text(encoding='utf-8'))
        result=submit(root,command['id'],command['kind'],command['data'])
    else:
        if not args.id:p.error('Original command ID required')
        result=wait(root,args.id)
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
