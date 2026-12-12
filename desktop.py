"""Independent desktop shell. Saved power-meter connections; no TEC access."""
import argparse
import ctypes
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import threading
import urllib.request
import urllib.error
from service import make_server,PROTOCOL
from model import VERSION
from updates import PRODUCT, UpdateManager, restart


def existing_service(url,device):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url+'/api/capabilities',timeout=2) as r:c=json.load(r)
    except urllib.error.URLError:return False
    if c.get('protocol')!=PROTOCOL:raise RuntimeError('本地端口已被其他程序占用；没有连接任何新设备。')
    if c.get('version')!=VERSION:raise RuntimeError('旧版功率监视器仍在运行，请先正常退出旧版。')
    if c.get('simulation')!=(device=='simulation'):raise RuntimeError('另一模式的功率监视器正在运行。')
    return True


class LocalService:
    def __init__(self,args):
        self.args=args
        self.url='http://127.0.0.1:'+str(args.port)
        self.server=None
        self.done=threading.Event()
        self.clean_shutdown=False
    @property
    def owned(self):return self.server is not None
    def start(self):
        if existing_service(self.url,self.args.device):return
        self.server=make_server(self.args.port,self.args.data_dir,self.args.device=='simulation')
        default_profile = Path(os.environ['LOCALAPPDATA']) / 'QchipPowerMonitor'
        if (getattr(sys, 'frozen', False) and self.args.device == 'hardware' and not self.args.headless
                and self.args.data_dir.resolve() == default_profile.resolve()):
            self.server.updates = UpdateManager(default_profile.parent / 'Programs' / PRODUCT)
        if self.args.headless:
            self.server.ready.set()
        self.server.model.start();threading.Thread(target=self.serve,name='Power HTTP cache',daemon=True).start()
    def serve(self):
        try:self.server.serve_forever()
        finally:
            try:
                self.server.model.shutdown()
                self.clean_shutdown=True
            finally:self.server.server_close();self.done.set()
    def stop(self):
        if not self.owned:
            return
        if not self.done.is_set():
            self.server.shutdown()
            self.done.wait(22)
        if self.server.updates.pending and not self.clean_shutdown:
            raise RuntimeError('采样或日志未能正常结束，已取消更新重启。')


def main():
    p=argparse.ArgumentParser(description='Qchip Power Monitor')
    p.add_argument('--device',choices=['hardware','simulation'],default='hardware')
    p.add_argument('--port',type=int);p.add_argument('--data-dir',type=Path)
    p.add_argument('--headless',action='store_true');p.add_argument('--hidden',action='store_true')
    args=p.parse_args();args.port=args.port or (28875 if args.device=='simulation' else 8875)
    if args.port!=(28875 if args.device=='simulation' else 8875):p.error('本机端口为8875，隔离模拟端口为28875')
    if args.device=='simulation' and args.data_dir is None:p.error('模拟模式必须显式指定独立data-dir')
    args.data_dir=args.data_dir or Path(os.environ['LOCALAPPDATA'])/'QchipPowerMonitor'
    args.data_dir.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(level=logging.INFO,handlers=[RotatingFileHandler(args.data_dir/'power.log',maxBytes=2_000_000,backupCount=2,encoding='utf-8')])
    try:
        if args.headless:
            service=LocalService(args)
            try:
                service.start()
                if service.owned:service.done.wait()
            finally:service.stop()
        else:
            from desktop_window import run_window
            service = LocalService(args)
            run_window(args,service,existing_service)
            if service.owned and service.clean_shutdown and service.server.updates.pending:
                restart(service.server.updates.pending, args)
    except Exception as e:
        logging.exception('Power monitor stopped')
        if not args.headless:ctypes.windll.user32.MessageBoxW(None,str(e),'Qchip Power Monitor',0x10)
        raise


if __name__=='__main__':main()
