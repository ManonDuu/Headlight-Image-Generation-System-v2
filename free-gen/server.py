"""Standalone loopback free-gen module. Does not start other modules."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from service import FreeService
from store import PRESET_RATIOS, Store

ROOT = Path(__file__).resolve().parent
PORT = 8777
ORIGIN = f'http://127.0.0.1:{PORT}'
TOKEN = secrets.token_urlsafe(32)
MAX_JSON_BYTES = 150_000_000


def build_provider(argv, boot):
    if '--preview' in argv:
        from providers import get_preview
        return get_preview()
    if '--recording' in argv:
        sys.path.insert(0, str(ROOT.parent / 'deploy'))
        from image_proxy import load_config
        from providers.free_proxy import RecordingProvider
        provider = RecordingProvider()
        cfg_path = os.environ.get('IMAGE_PROXY_CONFIG') or str(ROOT.parent / 'deploy' / 'image-proxy.example.json')
        raw = json.loads(Path(cfg_path).read_text())
        if not raw.get('apiKey'):
            raw = dict(raw)
            raw['apiKey'] = 'recording-key-not-real'
            tmp = Path('/tmp/free-gen-recording-config.json')
            tmp.write_text(json.dumps(raw))
            cfg_path = str(tmp)
        provider.attach_config(load_config(cfg_path))
        return provider
    if '--credential-stdin' in argv:
        proxy = boot.get('imageProxy') if isinstance(boot, dict) else None
        if not isinstance(proxy, dict) or not proxy.get('configPath'):
            print('反代版本缺少 imageProxy 配置。请先运行 python3 scripts/setup-proxy.py。未输出密钥，未调用模型。', file=sys.stderr)
            sys.exit(1)
        sys.path.insert(0, str(ROOT.parent / 'deploy'))
        from image_proxy import load_config
        from providers.free_proxy import FreeProxyProvider
        return FreeProxyProvider(load_config(proxy['configPath']))
    print('请通过 python3 scripts/run-proxy.py 启动，或使用 --preview / --recording。未调用模型。', file=sys.stderr)
    sys.exit(1)


def parse_args(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--port', type=int, default=PORT)
    parser.add_argument('--data', default=str(ROOT / 'data'))
    parser.add_argument('--preview', action='store_true')
    parser.add_argument('--recording', action='store_true')
    parser.add_argument('--credential-stdin', action='store_true')
    return parser.parse_args(argv)


def _boot():
    args = parse_args([a for a in sys.argv[1:] if a != '--credential-stdin'] + (['--credential-stdin'] if '--credential-stdin' in sys.argv else []))
    port = args.port
    origin = f'http://127.0.0.1:{port}'
    boot = json.loads(sys.stdin.read(16384)) if '--credential-stdin' in sys.argv else {}
    sys.path.insert(0, str(ROOT.parent / 'deploy'))
    provider = build_provider(sys.argv, boot)
    store = Store(Path(args.data))
    service = FreeService(store, provider)
    return args, port, origin, provider, store, service


ARGS = PORT = ORIGIN = PROVIDER = STORE = SERVICE = None
if __name__ == '__main__' or os.environ.get('FREE_GEN_FORCE_BOOT') == '1':
    ARGS, PORT, ORIGIN, PROVIDER, STORE, SERVICE = _boot()


class FreeServer(ThreadingHTTPServer):
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, status, body, mime='application/json; charset=utf-8'):
        raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(raw)

    def allowed(self):
        return True

    def _origin_ok(self):
        return self.headers.get('Origin') == ORIGIN and self.headers.get('X-Session-Token') == TOKEN

    def _read_json(self):
        length = int(self.headers.get('Content-Length') or '0')
        if length > MAX_JSON_BYTES:
            raise ValueError('请求体过大')
        raw = self.rfile.read(length) if length else b'{}'
        if not raw:
            return {}
        return json.loads(raw.decode('utf-8'))

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', ORIGIN)
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, X-Session-Token')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PATCH, DELETE, OPTIONS')
        self.end_headers()

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query or '')

        if path in ('/favicon.ico', '/free/favicon.ico'):
            return self.respond(204, b'', 'image/x-icon')
        if path in ('/', '/free', '/free/'):
            html = (ROOT / 'static' / 'index.html').read_bytes()
            return self.respond(200, html, 'text/html; charset=utf-8')
        if path in ('/app.js', '/free/app.js'):
            return self.respond(200, (ROOT / 'static' / 'app.js').read_bytes(), 'application/javascript; charset=utf-8')
        if path in ('/style.css', '/free/style.css'):
            return self.respond(200, (ROOT / 'static' / 'style.css').read_bytes(), 'text/css; charset=utf-8')

        if path == '/api/session':
            page = STORE.list(limit=20, offset=0)
            return self.respond(200, {
                'token': TOKEN,
                'origin': ORIGIN,
                'provider': {
                    'name': getattr(PROVIDER, 'name', 'unknown'),
                    'connected': bool(getattr(PROVIDER, 'connected', False)),
                    'model': getattr(PROVIDER, 'model', None),
                },
                'ratios': SERVICE.ratios(),
                'projects': STORE.list_projects(),
                'conversations': page['items'],
                'conversationsTotal': page['total'],
                'conversationsHasMore': page['hasMore'],
            })

        if path == '/api/projects':
            return self.respond(200, {'items': STORE.list_projects()})

        if path == '/api/conversations':
            limit = int((qs.get('limit') or ['20'])[0])
            offset = int((qs.get('offset') or ['0'])[0])
            q = (qs.get('q') or [''])[0]
            project_id = (qs.get('projectId') or [None])[0]
            return self.respond(200, STORE.list(limit=limit, offset=offset, q=q, project_id=project_id or None))

        if path.startswith('/api/conversations/'):
            parts = path.strip('/').split('/')
            if len(parts) == 3:
                try:
                    return self.respond(200, STORE.get(parts[2]))
                except ValueError as exc:
                    return self.respond(404, {'error': str(exc)})
            if len(parts) == 5 and parts[3] == 'images':
                try:
                    mime, blob = STORE.read_image(parts[2], parts[4])
                    return self.respond(200, blob, mime)
                except ValueError as exc:
                    return self.respond(404, {'error': str(exc)})

        return self.respond(404, {'error': 'not found'})

    def do_POST(self):
        if not self._origin_ok():
            return self.respond(403, {'error': 'session/origin required'})
        path = urlsplit(self.path).path
        try:
            data = self._read_json()
            if path == '/api/projects':
                return self.respond(200, STORE.create_project(data.get('name') or '未命名项目'))
            if path == '/api/conversations':
                return self.respond(200, STORE.create(
                    data.get('title') or '新对话',
                    data.get('aspectRatio') or 'auto',
                    data.get('projectId'),
                ))
            if path.startswith('/api/conversations/') and path.endswith('/messages'):
                cid = path.split('/')[3]
                meta = SERVICE.send(cid, data)
                return self.respond(200, meta)
            raise ValueError('操作无效')
        except RuntimeError as exc:
            self.respond(400, {'error': str(exc)})
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            self.respond(400, {'error': str(exc)})
        except Exception:
            self.respond(400, {'error': '任务处理失败，未自动重试'})

    def do_PATCH(self):
        if not self._origin_ok():
            return self.respond(403, {'error': 'session/origin required'})
        path = urlsplit(self.path).path
        parts = path.strip('/').split('/')
        try:
            data = self._read_json()
            if len(parts) == 3 and parts[0] == 'api' and parts[1] == 'projects':
                return self.respond(200, STORE.update_project(parts[2], data))
            if len(parts) == 3 and parts[0] == 'api' and parts[1] == 'conversations':
                return self.respond(200, STORE.patch(parts[2], data))
            return self.respond(404, {'error': 'not found'})
        except ValueError as exc:
            msg = str(exc)
            code = 404 if '不存在' in msg else 400
            return self.respond(code, {'error': msg})
        except (TypeError, json.JSONDecodeError) as exc:
            return self.respond(400, {'error': str(exc)})

    def do_DELETE(self):
        if not self._origin_ok():
            return self.respond(403, {'error': 'session/origin required'})
        path = urlsplit(self.path).path
        parts = path.strip('/').split('/')
        if len(parts) == 3 and parts[0] == 'api' and parts[1] == 'conversations':
            try:
                STORE.delete(parts[2])
                return self.respond(200, {'ok': True})
            except ValueError as exc:
                return self.respond(404, {'error': str(exc)})
        if len(parts) == 3 and parts[0] == 'api' and parts[1] == 'projects':
            try:
                return self.respond(200, STORE.delete_project(parts[2]))
            except ValueError as exc:
                return self.respond(404, {'error': str(exc)})
        return self.respond(404, {'error': 'not found'})


if __name__ == '__main__':
    if ARGS is None:
        ARGS, PORT, ORIGIN, PROVIDER, STORE, SERVICE = _boot()
    if '--preview' in sys.argv:
        print(f'自由生图预览：{ORIGIN}；未连接模型，不会生图。', flush=True)
    elif '--recording' in sys.argv:
        print(f'自由生图录制模式：{ORIGIN}；不访问真实反代。', flush=True)
    else:
        print(f'自由生图模块：{ORIGIN}；点击发送才调用已配置的反代。', flush=True)
    try:
        server = FreeServer(('127.0.0.1', PORT), Handler)
    except OSError as exc:
        print(f'自由生图无法绑定端口 {PORT}（系统错误码 {exc.errno}）；未调用模型。', file=sys.stderr, flush=True)
        sys.exit(1)
    server.serve_forever()
