"""Loopback-only, single-user development server; never expose to a network."""
import argparse, json, mimetypes, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from robot import Robot, RobotError

ROOT=Path(__file__).resolve().parent
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass  # Prompts and identifiers are not access-logged.
 def send(self,code,data,kind='application/json'):
  if kind=='application/json':data=json.dumps(data,ensure_ascii=False).encode()
  self.send_response(code);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(data)))
  self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
  self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Frame-Options','DENY')
  self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
  self.end_headers();self.wfile.write(data)
 def guard(self):
  hosts={'127.0.0.1:'+str(self.server.server_port),'localhost:'+str(self.server.server_port)}
  if self.headers.get('Host') not in hosts:raise RobotError('Invalid Host header. Use loopback URL.')
  origin=self.headers.get('Origin')
  if origin and origin not in {'http://'+h for h in hosts}:raise RobotError('Cross-origin request blocked.')
  if self.headers.get('Sec-Fetch-Site')=='cross-site':raise RobotError('Cross-site request blocked.')
 def body(self):
  if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise RobotError('JSON content type required.')
  n=int(self.headers.get('Content-Length','0'))
  if not 0<n<=8*1024*1024:raise RobotError('Request size limit exceeded.')
  body=json.loads(self.rfile.read(n))
  if not isinstance(body,dict):raise RobotError('JSON object required.')
  return body
 def handle_request(self,method):
  try:
   self.guard();p=urlparse(self.path).path;robot=self.server.robot
   if method=='GET' and p=='/':return self.send(200,(ROOT/'static/index.html').read_bytes(),'text/html; charset=utf-8')
   if method=='GET' and p=='/api/config':return self.send(200,robot.config)
   if method=='POST' and p=='/api/plan':return self.send(200,robot.plan(self.body()))
   match=re.fullmatch(r'/api/tasks/([a-f0-9]{32})(?:/(generate|review|revise))?',p)
   if match:
    tid,action=match.groups()
    if method=='GET' and not action:return self.send(200,robot.get(tid))
    if method=='DELETE' and not action:
     self.body();return self.send(200,robot.delete(tid))
    if method=='POST':
     body=self.body()
     if action=='generate':return self.send(200,robot.generate(tid,body.get('confirm')))
     if action=='revise':return self.send(200,robot.generate(tid,body.get('confirm'),True))
     if action=='review':return self.send(200,robot.review(tid,body))
   match=re.fullmatch(r'/assets/([a-f0-9]{32})/([a-f0-9]{32}\.(?:png|svg))',p)
   if method=='GET' and match:
    tid,name=match.groups();task=robot.get(tid)
    if not any(a['url']==p for a in task['artifacts']):raise RobotError('Artifact not found.')
    return self.send(200,(robot.path(tid)/name).read_bytes(),mimetypes.guess_type(name)[0])
   self.send(404,{'error':'Not found.'})
  except (RobotError,ValueError,TypeError,json.JSONDecodeError) as e:self.send(400,{'error':str(e)})
  except Exception:self.send(500,{'error':'Internal error. Check local state; no automatic retry.'})
 def do_GET(self):self.handle_request('GET')
 def do_POST(self):self.handle_request('POST')
 def do_DELETE(self):self.handle_request('DELETE')

def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--port',type=int,default=8765);parser.add_argument('--data',default=str(ROOT/'data'));args=parser.parse_args()
 server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler);server.robot=Robot(args.data)
 print(f'Image Robot: http://127.0.0.1:{args.port} — local single-user preview. Ctrl+C to stop.',flush=True)
 try:server.serve_forever()
 except KeyboardInterrupt:pass
 finally:server.server_close()
if __name__=='__main__':main()
