"""Controlled queue CLI run inside the shipped runtime, never a second agent."""
import argparse,json,sys
from pathlib import Path
def main(argv=None):
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser();parser.add_argument('--workspace',required=True);parser.add_argument('--action',choices=['connect','submit','wait'],required=True);parser.add_argument('--executable');parser.add_argument('--command');parser.add_argument('--id')
    args=parser.parse_args(argv);workspace=Path(args.workspace).resolve(strict=True)
    if not workspace.is_dir():parser.error('Existing owned task directory required')
    from blender_persistent_session import connect,submit,wait
    if args.action=='connect':
        if not args.executable:parser.error('Explicit Blender executable required')
        root,session=connect(workspace,args.executable);print(json.dumps(dict(root=str(root),session=session)));return 0
    root=workspace/'models/_live-session'
    if args.action=='submit':
        if not args.command:parser.error('Bound command JSON required')
        command=json.loads(Path(args.command).read_text(encoding='utf-8'));result=submit(root,command['id'],command['kind'],command['data'])
    else:
        if not args.id:parser.error('Original command ID required')
        result=wait(root,args.id)
    print(json.dumps(result,ensure_ascii=False));return 0
