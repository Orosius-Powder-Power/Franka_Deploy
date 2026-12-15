"""Local FR3 control desk. Run with the control host's RoboAPI interpreter."""
import argparse
import importlib
import json
import time
import signal
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from hardware import Hardware, desk_status
from Awomo.provider import AwomoProvider
from station_config import camera, robot
from Poke.provider import PokeBotProvider
from workbench import Workbench

HERE = Path(__file__).resolve().parent
CAMERA_PATHS = {f'/camera/{role}.jpg': role for role in camera.CAMERA_ROLES}
ASSETS = {'/': ('index.html','text/html; charset=utf-8'), '/app.js': ('app.js','application/javascript'),
          '/style.css': ('style.css','text/css')}


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, mime, data, stamp=None):
        self.send_response(code)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        if stamp is not None:
            self.send_header('X-Frame-Monotonic-S', str(stamp))
            self.send_header('X-Frame-Age-Ms', str(round((time.monotonic()-stamp)*1000)))
        self.end_headers()
        self.wfile.write(data)

    def result(self, value, code=200):
        self.reply(code,'application/json',json.dumps(value,ensure_ascii=False,allow_nan=False).encode())

    def local(self):
        port=self.server.server_port
        host=self.headers.get('Host','')
        if host not in (f'localhost:{port}',f'127.0.0.1:{port}') or self.headers.get('Origin') not in (None,'http://'+host):
            self.result({'error':'请从控制机本地地址或同端口 SSH 转发访问'},403)
            return False
        return True

    def do_GET(self):
        if not self.local(): return
        path=urlsplit(self.path).path
        app=self.server.app
        try:
            if path in ASSETS:
                file,mime=ASSETS[path]
                self.reply(200,mime,(HERE/'static'/file).read_bytes())
            elif path=='/api/models': self.result(app.catalog())
            elif path=='/api/status': self.result(app.status())
            elif path=='/api/desk': self.result(desk_status(self.server.robot_host))
            elif path in CAMERA_PATHS:
                data, stamp = app.camera(CAMERA_PATHS[path])
                self.reply(200, 'image/jpeg', data, stamp)
            elif path.startswith('/frames/'): self.reply(200,*app.frame(path))
            else: self.result({'error':'未知路径'},404)
        except (BrokenPipeError,ConnectionResetError):
            return
        except KeyError:
            self.result({'error':'帧已更新'},404)
        except Exception as e:
            self.result({'error':str(e)},503)

    def do_POST(self):
        if not self.local(): return
        app=self.server.app
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=16384 or self.headers.get_content_type()!='application/json':
                raise ValueError('需要 JSON 请求体')
            body=json.loads(self.rfile.read(size))
            if not isinstance(body,dict): raise ValueError('需要 JSON 对象')
            if self.path=='/api/start': data=app.start(body)
            elif self.path=='/api/home': data=app.start(body,home=True)
            elif self.path=='/api/observe': data=app.observe()
            elif self.path=='/api/stop': app.stop(); data={}
            elif self.path=='/api/heartbeat': app.heartbeat(body.get('id')); data={}
            else: return self.result({'error':'未知路径'},404)
            self.result(data)
        except (ValueError,RuntimeError,OSError) as e:
            self.result({'error':str(e)},400)

    def log_message(self, fmt, *args):
        pass


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port',type=int,default=8765)
    p.add_argument('--provider',action='append',default=[],metavar='MODULE:FACTORY')
    args=p.parse_args()
    log = logging.getLogger('fr3.workbench')
    log.setLevel(logging.INFO)
    log.addHandler(logging.StreamHandler())
    providers={'pokebot':PokeBotProvider(), 'awomo':AwomoProvider()}
    for spec in args.provider:
        module,factory=spec.split(':')
        provider=getattr(importlib.import_module(module),factory)()
        if provider.name in providers: p.error('重复的 provider 名称')
        providers[provider.name]=provider
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    with ThreadingHTTPServer(('127.0.0.1',args.port),Handler) as server:
        server.robot_host = robot.load_config().arm.host
        server.app=Workbench(providers,Hardware)
        print(f'Franka 控制台 http://127.0.0.1:{server.server_port}',flush=True)
        try: server.serve_forever()
        except KeyboardInterrupt: pass
        finally: server.app.close()

if __name__=='__main__':
    main()
