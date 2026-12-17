"""Explicit local MCP stdio connections (2025-06-18 transport/lifecycle).

No server is started on app launch. No inherited API credentials, shell command
composition, automatic tool calls, reconnect or replay of an uncertain job.
"""
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time

MAX_MESSAGE = 8 * 1024 * 1024
PROTOCOLS = {'2024-11-05', '2025-03-26', '2025-06-18'}


def validate_profile(value):
    if not isinstance(value, dict) or set(value) - {'name', 'command', 'args', 'cwd'}:
        raise ValueError('连接仅接受 name、command、args、cwd；不要在此保存密钥。')
    command = value.get('command')
    args = value.get('args', [])
    if not isinstance(command, str) or not Path(command).is_absolute() or not Path(command).is_file():
        raise ValueError('command 须是本机已安装服务启动器的完整文件路径。')
    if Path(command).suffix.lower() not in ('.exe', ''):
        raise ValueError('请选择 python.exe、node.exe 或本机服务 EXE；脚本路径放在 args 中。')
    if not isinstance(args, list) or len(args) > 40 or any(not isinstance(arg, str) or len(arg) > 4000 or '\x00' in arg for arg in args):
        raise ValueError('args 须是字符串数组，最多 40 项。')
    cwd = value.get('cwd') or str(Path(command).parent)
    if not isinstance(cwd, str) or not Path(cwd).is_dir():
        raise ValueError('服务工作目录不存在。')
    name = value.get('name', '本机绘图工具')
    if not isinstance(name, str) or not 1 <= len(name) <= 80:
        raise ValueError('连接名称最多 80 字。')
    return {'name': name, 'command': command, 'args': list(args), 'cwd': cwd}


def clean_environment():
    names = {'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATH', 'PATHEXT', 'TEMP', 'TMP', 'USERPROFILE',
             'APPDATA', 'LOCALAPPDATA', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'HOMEDRIVE', 'HOMEPATH'}
    env = {key: value for key, value in os.environ.items() if key.upper() in names}
    env.update(PYTHONUTF8='1', PYTHONNOUSERSITE='1')
    return env


class ToolUncertain(RuntimeError):
    pass


class ToolRejected(ValueError):
    pass


class StdioMCP:
    def __init__(self, profile, timeout=45, *, startup_timeout=None):
        self.profile = validate_profile(profile)
        self.timeout = timeout
        self.startup_timeout = max(5,timeout) if startup_timeout is None else startup_timeout
        self.process = None
        self.inbox = queue.Queue(maxsize=128)
        self.request_lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.counter = 0
        self.tools = {}
        self.initialized = False
        self.progress_handler = None

    def connect(self):
        if self.process is not None:
            raise ValueError('连接已启动。')
        self.process = subprocess.Popen([self.profile['command'], *self.profile['args']],
            cwd=self.profile['cwd'], env=clean_environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, shell=False, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        threading.Thread(target=self._read, name='Yingzao-MCP-read', daemon=True).start()
        try:
            result = self.request('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                          'clientInfo': {'name': 'Yingzao', 'version': '1.0'}},timeout=self.startup_timeout)
            if result.get('protocolVersion') not in PROTOCOLS or not isinstance(result.get('capabilities', {}).get('tools'), dict):
                raise ValueError('服务未协商可用的 MCP 工具协议。')
            self.send({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
            self.initialized = True
            cursor = None
            seen = set()
            for page in range(10):
                params = {'cursor': cursor} if cursor else {}
                listing = self.request('tools/list', params,timeout=self.startup_timeout)
                for tool in listing.get('tools', []):
                    if not isinstance(tool, dict) or not isinstance(tool.get('name'), str) or not isinstance(tool.get('inputSchema'), dict):
                        raise ValueError('工具目录格式无效。')
                    self.tools[tool['name']] = tool
                    if len(self.tools) > 500:
                        raise ValueError('服务工具过多，请使用范围明确的绘图服务。')
                cursor = listing.get('nextCursor')
                if not cursor:
                    return list(self.tools.values())
                if not isinstance(cursor, str) or cursor in seen:
                    raise ValueError('工具目录分页无效。')
                seen.add(cursor)
            raise ValueError('工具目录分页超过限制。')
        except Exception:
            self.close()
            raise

    def _read(self):
        try:
            while True:
                line = self.process.stdout.readline(MAX_MESSAGE + 1)
                if not line:
                    raise EOFError('工具服务已断开。')
                if len(line) > MAX_MESSAGE:
                    raise ValueError('工具消息超过 8 MiB。')
                message = json.loads(line.decode('utf-8'))
                if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
                    raise ValueError('工具服务输出不是 MCP 消息。')
                if 'method' in message and 'id' in message:
                    if message['method'] == 'ping':
                        self.send({'jsonrpc': '2.0', 'id': message['id'], 'result': {}})
                    else:
                        # No model sampling, credentials, user elicitation or
                        # filesystem roots are delegated to a server implicitly.
                        self.send({'jsonrpc': '2.0', 'id': message['id'],
                                   'error': {'code': -32601, 'message': 'Client capability not enabled'}})
                elif message.get('method')=='notifications/progress':
                    if callable(self.progress_handler):
                        try:self.progress_handler(message.get('params',{}))
                        except Exception:pass # A display failure must not lose a paid/tool result.
                elif 'id' in message:
                    self.inbox.put_nowait(message)
        except Exception as exc:
            try:
                self.inbox.put_nowait(exc)
            except queue.Full:
                pass

    def send(self, message):
        raw = json.dumps(message, ensure_ascii=False, separators=(',', ':')).encode() + b'\n'
        if len(raw) > MAX_MESSAGE:
            raise ValueError('工具请求超过 8 MiB。')
        with self.write_lock:
            if self.process is None or self.process.poll() is not None:
                raise EOFError('工具服务不可用。')
            self.process.stdin.write(raw)
            self.process.stdin.flush()

    def request(self, method, params, *, timeout=None):
        with self.request_lock:
            self.counter += 1
            ident = self.counter
            try:
                self.send({'jsonrpc': '2.0', 'id': ident, 'method': method, 'params': params})
                deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
                while True:
                    response = self.inbox.get(timeout=max(.01, deadline - time.monotonic()))
                    if isinstance(response, Exception):
                        raise response
                    if response.get('id') != ident:
                        if time.monotonic() >= deadline:
                            raise queue.Empty()
                        continue
                    if 'error' in response:
                        raise ToolRejected('工具服务拒绝请求：' + str(response['error'].get('message', '请求失败'))[:600])
                    if not isinstance(response.get('result'), dict):
                        raise ValueError('工具返回结果格式无效。')
                    return response['result']
            except ToolRejected:
                raise
            except Exception as exc:
                if method == 'tools/call':
                    try:self.send({'jsonrpc': '2.0', 'method': 'notifications/cancelled', 'params': {'requestId': ident, 'reason': 'Client stopped waiting'}})
                    except (OSError, ValueError, EOFError):pass
                    raise ToolUncertain('工具请求结果未知，未自动重发；请在绘图软件中核对。') from None
                raise RuntimeError('工具连接未完成：' + str(exc)) from None

    def call(self, name, arguments):
        if not self.initialized or name not in self.tools:
            raise ValueError('请选择当前连接实际提供的工具。')
        if not isinstance(arguments, dict):
            raise ValueError('工具参数必须是 JSON 对象。')
        schema = self.tools[name]['inputSchema']
        if any(key not in arguments for key in schema.get('required', [])):
            raise ValueError('缺少工具要求的参数，请查看参数说明。')
        if schema.get('additionalProperties') is False and set(arguments) - set(schema.get('properties', {})):
            raise ValueError('参数包含工具未声明的字段。')
        params={'name':name,'arguments':arguments}
        if callable(self.progress_handler):params['_meta']={'progressToken':'yingzao-local-'+str(self.counter+1)}
        return self.request('tools/call',params)

    def close(self):
        process, self.process = self.process, None
        self.initialized = False
        if process is None:
            return
        try:
            process.stdin.close()
            process.wait(timeout=.8)
        except (OSError, subprocess.TimeoutExpired):
            process.terminate()
            try:
                process.wait(timeout=.8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=.8)
        finally:
            for stream in (process.stdout, process.stdin):
                try:
                    stream.close()
                except OSError:
                    pass


def call_project_tool(store, pid, client, name, arguments):
    """Persist intent and returned receipt; never import arbitrary output as art."""
    from production_store import identifier
    identifier(pid)
    rid = store.start(pid, 'tool:' + name)
    try:
        result = client.call(name, arguments)
        relative = 'tool-receipts/' + rid + '.json'
        output = store.file(pid, relative)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        data=result.get('structuredContent',{})
        unknown=isinstance(data,dict) and data.get('outcome')=='unknown'
        for block in result.get('content',[]):
            if block.get('type')=='text' and block.get('text','').lstrip().startswith('{'):
                try:
                    data=json.loads(block['text'])
                    unknown=unknown or (isinstance(data,dict) and data.get('outcome')=='unknown')
                except ValueError:pass
        if unknown:result['isError']=True
        store.finish(pid, rid, error='工具结果未知，请先核对回执。' if unknown else '工具报告失败，请查看回执。' if result.get('isError') else None,
                     uncertain=unknown,
                     extra={'connection': client.profile['name'], 'tool': name, 'receipt': relative})
        return result
    except Exception as exc:
        store.finish(pid, rid, error=str(exc), uncertain=isinstance(exc, ToolUncertain))
        raise
