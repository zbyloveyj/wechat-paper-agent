"""Loopback-only dashboard. No generic file server, shell endpoints or remote scripts."""
from contextlib import closing
import datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
import webbrowser

import catalog as c
import library_db as lib
import radar


class Dashboard(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port):
        super().__init__(('127.0.0.1', port), Handler)
        self.local = f'127.0.0.1:{self.server_port}'
        self.token = secrets.token_hex(24)
        self.guard = threading.Lock()
        self.running = False
        self.message = ''
        self.closing = threading.Event()

    def start_sync(self, force):
        with self.guard:
            if self.running:
                return False
            self.running = True

        def work():
            try:
                radar.sync(force=force)
                self.message = ''
            except Exception as exc:
                self.message = '同步中断，请查看本机配置 · ' + radar.error_name(exc)
            finally:
                with self.guard:
                    self.running = False
        threading.Thread(target=work, daemon=True).start()
        return True

    def schedule(self):
        while not self.closing.is_set():
            self.start_sync(False)
            self.closing.wait(45)

    def server_close(self):
        self.closing.set()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data, mime='application/json'):
        if mime == 'application/json':
            data = lib.dump(data)
        raw = data.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; connect-src 'self'; img-src 'self' data:; "
                         "style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.end_headers()
        self.wfile.write(raw)

    def local(self, auth=True):
        host = self.headers.get('Host')
        origin = self.headers.get('Origin')
        return (host == self.server.local and (not origin or origin == 'http://' + self.server.local)
                and (not auth or secrets.compare_digest(self.headers.get('X-Radar-Key', ''), self.server.token)))

    def do_GET(self):
        if not self.local(False):
            return self.reply(403, {})
        files = {'/': ('index.html', 'text/html'), '/app.css': ('app.css', 'text/css'),
                 '/app.js': ('app.js', 'text/javascript')}
        if self.path in files:
            filename, mime = files[self.path]
            text = (lib.ROOT / 'web' / filename).read_text(encoding='utf-8')
            return self.reply(200, text.replace('RADAR_TOKEN', self.server.token), mime)
        if not self.local():
            return self.reply(403, {})
        if self.path == '/api/library':
            with closing(lib.connect()) as db:
                snap = lib.snapshot(db)
            try:
                sources = radar.source_names()
            except (KeyError, ValueError, TypeError):
                sources = ['MCP 配置异常']
            snap.update(busy=self.server.running, message=self.server.message, sources=sources,
                        mcp=radar.bridge.installed(), root=str(lib.ROOT))
            return self.reply(200, snap)
        if self.path == '/api/report':
            with closing(lib.connect()) as db:
                return self.reply(200, radar.current_report(db), 'text/markdown')
        return self.reply(404, {})

    def do_POST(self):
        if not self.local() or self.headers.get_content_type() != 'application/json':
            return self.reply(403, {})
        try:
            n = int(self.headers.get('Content-Length', '0'))
            if not 1 <= n <= 150000:
                raise ValueError('请求大小不正确')
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict):
                raise ValueError('请提交正确的配置')
            with closing(lib.connect()) as db:
                if self.path == '/api/sync':
                    out = {'started': self.server.start_sync(True)}
                elif self.path == '/api/preview':
                    out = lib.preview(db, body['profile'], body.get('request', ''))
                elif self.path == '/api/remove-profile':
                    out = lib.remove_profile(db, body['name'], body['revision'])
                elif self.path == '/api/config':
                    if self.server.running or any(r['status'] == 'running' and
                            c.now() - dt.datetime.fromisoformat(r['started']) < dt.timedelta(hours=2)
                            for r in lib.recent(db, 1)):
                        return self.reply(409, {'error': '正在追踪，结束后可以修改主题'})
                    if 'profile' in body:
                        out = lib.save_config(db, body['profile'], expected=body['revision'],
                                              create=body.get('create') is True)
                    else:
                        # Old clients may only send tracking fields. Keep the user's other preferences.
                        out = lib.save_config(db, {**lib.config(db), **body})
                    radar.save_report(str(c.now().date()), radar.current_report(db), out)
                elif self.path == '/api/paper':
                    out = lib.mark(db, int(body['id']), state=body.get('state'),
                                   note=body.get('note'), star=body.get('star'))
                elif self.path == '/api/exclude':
                    if not isinstance(body.get('dois'), list):
                        raise ValueError('需要 DOI 列表')
                    out = {'excluded': lib.exclude(db, body['dois'])}
                elif self.path == '/api/prepare':
                    out = radar.prepare_one(int(body['id']))
                else:
                    return self.reply(404, {})
            self.reply(200, out)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            self.reply(400, {'error': str(exc)[:160]})
        except Exception as exc:
            self.reply(502, {'error': '操作未完成 · ' + radar.error_name(exc)})


def serve(port=8765, launch=False):
    try:
        server = Dashboard(port)
    except OSError:
        # A second double-click can reuse the running workbench, without opening another website.
        import urllib.request
        url = f'http://127.0.0.1:{port}/'
        if launch:
            class LocalOnly(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *args):
                    return None
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), LocalOnly)
            with opener.open(url, timeout=2) as response:
                if b'paper-radar-workbench' in response.read(1024):
                    webbrowser.open(url)
                    return
        raise
    url = 'http://' + server.local + '/'
    print('Paper Radar · ' + url + '  (Ctrl+C 停止)', flush=True)
    threading.Thread(target=server.schedule, daemon=True).start()
    if launch:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
