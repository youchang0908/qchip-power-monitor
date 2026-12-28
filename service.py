"""Loopback state/intent API; HTTP handlers never access an instrument."""
import io
import json
import mimetypes
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from zipfile import ZipFile, ZIP_DEFLATED
from model import Monitor,VERSION
import power_log
from updates import UpdateError, UpdateManager

ASSET_ROOT=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parent))
PROTOCOL='qchip.power.local.v1'
LOG_PATH = '/api/power/v1/log/'
UPDATE_PATH = '/api/power/v1/update/'
NOTEBOOK_FILES = ('power_monitor.py', 'PowerMonitor.ipynb')


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def trusted(self,writing=False):
        host=self.headers.get('Host','');origin=self.headers.get('Origin')
        return host in self.server.allowed_hosts and (not origin or origin=='http://'+host) and self.headers.get('Sec-Fetch-Site')!='cross-site' and (
            not writing or secrets.compare_digest(self.headers.get('X-Qchip-Token',''),self.server.token))
    def send_bytes(self,data,content_type,status=200,filename=None):
        self.send_response(status);self.send_header('Content-Type',content_type);self.send_header('Content-Length',str(len(data)))
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        try:self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
    def send(self,data,status=200):self.send_bytes(json.dumps(data,ensure_ascii=False,allow_nan=False).encode(),'application/json; charset=utf-8',status)
    def do_GET(self):
        if not self.trusted():return self.send({'error':'不允许的请求来源'},403)
        url = urlparse(self.path)
        path = url.path
        if path=='/api/session':return self.send({'protocol':PROTOCOL,'token':self.server.token})
        if path=='/api/capabilities':return self.send({'protocol':PROTOCOL,'version':VERSION,'simulation':self.server.model.simulation,'instrument_queries_only':False,'wavelength_nm':True,'ready':self.server.ready.is_set(),'fresh_sample':True})
        if path=='/api/power/v1/state':return self.send(self.server.model.snapshot())
        if path=='/api/power/v1/sample':return self.get_sample(url.query)
        if path=='/licenses.txt':
            notices = b'\n\n'.join((ASSET_ROOT / name).read_bytes() for name in ('LICENSE','THIRD_PARTY_NOTICES.txt'))
            return self.send_bytes(notices, 'text/plain; charset=utf-8', filename='Power-Monitor-Licenses.txt')
        if path=='/api/power/v1/jupyter.zip':
            data = io.BytesIO()
            try:
                with ZipFile(data, 'w', ZIP_DEFLATED) as archive:
                    archive.writestr('LICENSE', (ASSET_ROOT / 'LICENSE').read_bytes())
                    for filename in NOTEBOOK_FILES:
                        archive.writestr(filename, (ASSET_ROOT / 'notebook' / filename).read_bytes())
            except OSError:
                return self.send({'error':'Jupyter 示例不可用'},503)
            return self.send_bytes(data.getvalue(), 'application/zip', filename=f'Qchip-Power-Monitor-{VERSION}-Jupyter.zip')
        if path.startswith(LOG_PATH):
            if not self.trusted(True):
                return self.send({'error':'会话无效，请重新打开窗口'},403)
            return self.get_history(path[len(LOG_PATH):], url.query)
        name={'/':'index.html','/app.js':'app.js','/app.css':'app.css'}.get(path)
        if not name:return self.send({'error':'不存在'},404)
        p=ASSET_ROOT/'dist'/name
        if not p.is_file():return self.send({'error':'界面资源尚未构建'},503)
        self.send_bytes(p.read_bytes(),mimetypes.guess_type(name)[0] or 'application/octet-stream')

    def get_sample(self, query):
        if not self.server.ready.is_set():
            return self.send({'error':'Power Monitor 尚未就绪'}, 503)
        try:
            params = parse_qs(query, strict_parsing=True, keep_blank_values=True, max_num_fields=3)
            if set(params) != {'id', 'stream_id', 'timeout_ms'}:
                raise ValueError()
            key, stream, ms = (params[k][0] for k in ('id', 'stream_id', 'timeout_ms'))
            if (not re.fullmatch(r'pm-[a-zA-Z0-9_-]{1,40}', key)
                    or not re.fullmatch(r'[a-f0-9]{32}', stream)
                    or not re.fullmatch(r'[0-9]{1,5}', ms) or not 1 <= int(ms) <= 12000):
                raise ValueError()
        except ValueError:
            return self.send({'error':'功率读取参数无效'}, 400)
        if not self.server.sample_slots.acquire(blocking=False):
            return self.send({'error':'等待功率读数的请求过多'}, 429)
        try:
            sample = self.server.model.next_sample(key, stream, int(ms) / 1000)
        except TimeoutError as error:
            return self.send({'error':str(error)}, 408)
        except RuntimeError as error:
            return self.send({'error':str(error)}, 409)
        finally:
            self.server.sample_slots.release()
        return self.send(sample)

    def get_history(self, action, query):
        try:
            params = {}
            fields = parse_qs(query, strict_parsing=True, max_num_fields=6) if query else {}
            for key, values in fields.items():
                if len(values) != 1:
                    raise ValueError('日志查询参数重复')
                params[key] = values[0]
            model = self.server.model
            directory = power_log.validate_directory(model.log.snapshot()['directory'], model.simulation_root)
            if action == 'catalog':
                if params:
                    raise ValueError('通道列表不需要额外参数')
                return self.send(power_log.catalog(directory))
            start, end = power_log.range_params(params)
            if action == 'series':
                channels = power_log.device_ids(params['channels'].split(','))
                return self.send(power_log.history_series(directory, start, end, channels))
            channel, = power_log.device_ids([params['channel']])
            if action == 'table':
                return self.send(power_log.history_table(directory, start, end, channel, int(params.get('page', 0))))
            if action == 'export.csv':
                return self.send_bytes(power_log.export_csv(directory, start, end, channel), 'text/csv; charset=utf-8')
            return self.send({'error':'日志接口不存在'},404)
        except (ValueError, KeyError) as error:
            return self.send({'error':str(error) if isinstance(error, ValueError) else '日志查询参数不完整'},400)
        except sqlite3.OperationalError as error:
            message = '查询超时，请缩短时间范围' if str(error) == 'interrupted' else '日志暂时无法读取，请重试'
            return self.send({'error':message},503)
        except (sqlite3.Error, OSError):
            return self.send({'error':'日志暂时无法读取，请检查目录和数据库'},503)
    def do_POST(self):
        if not self.trusted(True):return self.send({'error':'会话无效，请重新打开窗口'},403)
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=16384 or self.headers.get('Content-Type')!='application/json':raise ValueError('请求格式无效')
            data=json.loads(self.rfile.read(length));path=urlparse(self.path).path
            if path.startswith(UPDATE_PATH):
                response = self.server.updates.request(path[len(UPDATE_PATH):], data)
                self.send(response)
                if response.get('status') == 'restarting':
                    threading.Thread(target=self.server.shutdown,daemon=True).start()
                return
            if path=='/api/power/v1/intent':return self.send(self.server.model.intent(data))
            if path=='/api/shutdown' and data=={}:
                self.send({'status':'stopping'});threading.Thread(target=self.server.shutdown,daemon=True).start();return
            raise ValueError('不支持的请求')
        except UpdateError as error:self.send({'error':str(error)},409)
        except (ValueError,TypeError,KeyError) as e:self.send({'error':str(e)},400)
        except OSError:self.send({'error':'本机设置无法保存，请检查磁盘与目录权限'},500)


def make_server(port,directory,simulation=False,model=None):
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler);server.daemon_threads=True
    server.allowed_hosts={'127.0.0.1:'+str(server.server_port),'localhost:'+str(server.server_port)}
    server.token=secrets.token_urlsafe(32)
    server.updates = UpdateManager()
    server.ready = threading.Event()
    server.sample_slots = threading.BoundedSemaphore(32)
    try:server.model=model or Monitor(directory,simulation)
    except Exception:server.server_close();raise
    return server
