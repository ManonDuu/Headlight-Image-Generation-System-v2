"""Offline free-gen tests. Uses local recording provider / fake HTTP only."""
import base64
import io
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from urllib.parse import quote
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
FREE = ROOT / 'free-gen'

TINY_PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAoAAAAKCAYAAACNMs+9AAAAFUlEQVR42mNk+M9Qz0AEYBxVSF+FABJADveWkH6mAAAAAElFTkSuQmCC'
)


def make_png(w=24, h=32, color=(20, 80, 160)):
    buf = io.BytesIO()
    Image.new('RGB', (w, h), color).save(buf, format='PNG')
    return buf.getvalue()


def make_jpeg(w=24, h=32):
    buf = io.BytesIO()
    Image.new('RGB', (w, h), (20, 80, 160)).save(buf, format='JPEG')
    return buf.getvalue()


def make_webp(w=16, h=16):
    buf = io.BytesIO()
    Image.new('RGB', (w, h), (200, 10, 10)).save(buf, format='WEBP')
    return buf.getvalue()


def make_paint_mask(w=40, h=40):
    img = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    px = img.load()
    for y in range(10, 30):
        for x in range(10, 30):
            px[x, y] = (222, 128, 91, 220)
    out = io.BytesIO()
    img.save(out, format='PNG')
    return out.getvalue()


def data_url(mime, blob):
    return f'data:{mime};base64,' + base64.b64encode(blob).decode()


def _load_free_providers():
    """Load free-gen's own providers package even if another module's `providers` was imported first."""
    import importlib.util
    loaded = sys.modules.get('providers')
    if loaded is not None and Path(getattr(loaded, '__file__', '') or '/').resolve().parent == (FREE / 'providers').resolve():
        return
    for name in [n for n in sys.modules if n == 'providers' or n.startswith('providers.')]:
        del sys.modules[name]
    sys.path.insert(0, str(FREE))
    spec = importlib.util.spec_from_file_location(
        'providers', FREE / 'providers' / '__init__.py', submodule_search_locations=[str(FREE / 'providers')])
    module = importlib.util.module_from_spec(spec)
    sys.modules['providers'] = module
    spec.loader.exec_module(module)


class FakeCockpit(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_):
        pass

    def _read(self):
        return self.rfile.read(int(self.headers.get('Content-Length', '0')))

    def _send(self, status, body, mime='application/json'):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = self._read()
        self.server.posts.append({
            'path': self.path,
            'type': self.headers.get('Content-Type', ''),
            'auth': self.headers.get('Authorization'),
            'body': body,
        })
        b64 = base64.b64encode(TINY_PNG).decode()
        self._send(200, json.dumps({'data': [{'b64_json': b64}], 'usage': {}}))


def start_fake():
    server = ThreadingHTTPServer(('127.0.0.1', 0), FakeCockpit)
    server.posts = []
    server.mode = 'ok'
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class FreeGenOfflineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name) / 'data'
        cls.data.mkdir()
        cls.proc = subprocess.Popen(
            [sys.executable, 'server.py', '--recording', '--port', '18777', '--data', str(cls.data)],
            cwd=str(FREE),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        deadline = time.time() + 15
        last = None
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                out = cls.proc.stdout.read() if cls.proc.stdout else ''
                raise RuntimeError('free-gen recording server exited early: ' + out)
            try:
                cls.token = cls._session()['token']
                break
            except Exception as exc:
                last = exc
                time.sleep(0.1)
        else:
            raise RuntimeError(f'free-gen server not ready: {last}')

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.tmp.cleanup()

    @classmethod
    def _session(cls):
        req = urllib.request.Request('http://127.0.0.1:18777/api/session')
        with urllib.request.urlopen(req, timeout=5) as res:
            return json.loads(res.read().decode())

    def _headers(self):
        return {
            'Host': '127.0.0.1:18777',
            'Origin': 'http://127.0.0.1:18777',
            'X-Session-Token': self.token,
            'Content-Type': 'application/json',
        }

    def _json(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            'http://127.0.0.1:18777' + path,
            data=data,
            headers=self._headers(),
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                return res.status, json.loads(res.read().decode())
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode()
            try:
                parsed = json.loads(payload)
            except Exception:
                parsed = {'error': payload}
            return exc.code, parsed

    def test_session_has_projects_and_auto_ratio(self):
        session = self._session()
        self.assertIn('token', session)
        self.assertIn('projects', session)
        self.assertIn('conversations', session)
        self.assertIn('auto', session['ratios'])
        self.assertTrue(session['provider']['connected'])

    def test_projects_crud_and_safe_delete(self):
        code, proj = self._json('POST', '/api/projects', {'name': '奥迪车灯'})
        self.assertEqual(code, 200)
        self.assertTrue(proj['id'].startswith('p-'))
        code, conv = self._json('POST', '/api/conversations', {
            'title': '项目内对话', 'aspectRatio': 'auto', 'projectId': proj['id']
        })
        self.assertEqual(code, 200)
        self.assertEqual(conv['projectId'], proj['id'])
        code, renamed = self._json('PATCH', f"/api/projects/{proj['id']}", {'name': '奥迪改名'})
        self.assertEqual(code, 200)
        self.assertEqual(renamed['name'], '奥迪改名')
        code, deleted = self._json('DELETE', f"/api/projects/{proj['id']}")
        self.assertEqual(code, 200)
        code, got = self._json('GET', f"/api/conversations/{conv['id']}")
        self.assertEqual(code, 200)
        self.assertIsNone(got['projectId'])
        self.assertEqual(got['title'], '项目内对话')

    def test_conversation_rename_move_search_pagination(self):
        _, p1 = self._json('POST', '/api/projects', {'name': '分页项目'})
        titles = []
        for i in range(5):
            title = f'搜索样本-{i}-独特词XYZ'
            _, c = self._json('POST', '/api/conversations', {
                'title': title, 'aspectRatio': '1:1', 'projectId': p1['id'] if i % 2 == 0 else None
            })
            titles.append(c['id'])
        code, patched = self._json('PATCH', f'/api/conversations/{titles[1]}', {
            'title': '已重命名对话-独特词XYZ', 'projectId': p1['id']
        })
        self.assertEqual(code, 200)
        self.assertEqual(patched['title'], '已重命名对话-独特词XYZ')
        self.assertEqual(patched['projectId'], p1['id'])
        code, page = self._json('GET', '/api/conversations?limit=2&offset=0&q=' + quote('独特词XYZ'))
        self.assertEqual(code, 200)
        self.assertGreaterEqual(page['total'], 5)
        self.assertEqual(len(page['items']), 2)
        self.assertTrue(page['hasMore'])
        code, page2 = self._json('GET', '/api/conversations?limit=2&offset=2&q=' + quote('独特词XYZ'))
        self.assertEqual(code, 200)
        self.assertEqual(len(page2['items']), 2)
        ids = {i['id'] for i in page['items']} | {i['id'] for i in page2['items']}
        self.assertEqual(len(ids), 4)

    def test_auto_and_custom_ratio(self):
        _, conv = self._json('POST', '/api/conversations', {'aspectRatio': 'auto'})
        png = make_png(1600, 900)
        code, meta = self._json('POST', f"/api/conversations/{conv['id']}/messages", {
            'text': '横向构图',
            'aspectRatio': 'auto',
            'images': [data_url('image/png', png)],
            'continueFromLast': False,
        })
        self.assertEqual(code, 200)
        user = meta['messages'][0]
        self.assertEqual(user['aspectRatio'], 'auto')
        self.assertEqual(user['resolvedRatio'], '16:9')
        assistant = meta['messages'][1]
        self.assertEqual(assistant['status'], 'completed')

        _, conv2 = self._json('POST', '/api/conversations', {'aspectRatio': '7:3'})
        code, meta2 = self._json('POST', f"/api/conversations/{conv2['id']}/messages", {
            'text': '超宽',
            'aspectRatio': '7:3',
        })
        self.assertEqual(code, 200)
        self.assertEqual(meta2['messages'][0]['resolvedRatio'], '7:3')

        code, err = self._json('POST', '/api/conversations', {'aspectRatio': '10:1'})
        self.assertEqual(code, 400)

    def test_more_than_four_images(self):
        _, conv = self._json('POST', '/api/conversations', {})
        images = [data_url('image/png', make_png(12, 12, (i * 20, 40, 60))) for i in range(6)]
        code, meta = self._json('POST', f"/api/conversations/{conv['id']}/messages", {
            'text': '六张参考',
            'aspectRatio': '1:1',
            'images': images,
            'continueFromLast': False,
        })
        self.assertEqual(code, 200)
        self.assertEqual(len(meta['messages'][0]['imageIds']), 6)
        self.assertEqual(meta['messages'][1]['status'], 'completed')

    def test_webp_auto_conversion(self):
        sys.path.insert(0, str(FREE))
        from store import normalize_image_bytes, decode_data_url
        webp = make_webp()
        mime, blob = normalize_image_bytes(webp)
        self.assertEqual(mime, 'image/png')
        self.assertTrue(blob.startswith(b'\x89PNG\r\n\x1a\n'))
        _, conv = self._json('POST', '/api/conversations', {})
        code, meta = self._json('POST', f"/api/conversations/{conv['id']}/messages", {
            'text': 'webp参考',
            'aspectRatio': '1:1',
            'images': [data_url('image/webp', webp)],
            'continueFromLast': False,
        })
        self.assertEqual(code, 200)
        img_id = meta['messages'][0]['imageIds'][0]
        self.assertTrue(img_id.endswith('.png'))

    def test_reference_image_ids_and_multiturn_context(self):
        _, conv = self._json('POST', '/api/conversations', {})
        code, meta1 = self._json('POST', f"/api/conversations/{conv['id']}/messages", {
            'text': '第一轮：红色车灯',
            'aspectRatio': '1:1',
            'images': [data_url('image/png', make_png())],
            'continueFromLast': False,
        })
        self.assertEqual(code, 200)
        out_id = meta1['messages'][1]['resultImageId']
        code, meta2 = self._json('POST', f"/api/conversations/{conv['id']}/messages", {
            'text': '第二轮：再亮一点',
            'aspectRatio': '1:1',
            'referenceImageIds': [out_id],
            'continueFromLast': False,
        })
        self.assertEqual(code, 200)
        self.assertIn(out_id, meta2['messages'][-2]['imageIds'])
        # Provider should have received context from prior turn
        # Inspect recording via a fresh in-process call
        _load_free_providers()
        from providers.free_proxy import RecordingProvider, _compose_prompt
        from providers import FreeRequest
        prompt = _compose_prompt(
            FreeRequest(
                prompt='第三轮',
                ratio='1:1',
                context=({'role': 'user', 'text': '第一轮：红色车灯'},),
            ),
            '1:1',
            'none',
        )
        self.assertIn('Prior conversation context', prompt)
        self.assertIn('第一轮：红色车灯', prompt)

    def test_continue_from_last_with_new_uploads(self):
        _, conv = self._json('POST', '/api/conversations', {})
        code, meta1 = self._json('POST', f"/api/conversations/{conv['id']}/messages", {
            'text': '先出一张',
            'aspectRatio': '1:1',
            'images': [data_url('image/png', make_png(20, 20))],
            'continueFromLast': False,
        })
        self.assertEqual(code, 200)
        out_id = meta1['messages'][1]['resultImageId']
        code, meta2 = self._json('POST', f"/api/conversations/{conv['id']}/messages", {
            'text': '结合上一张和新参考',
            'aspectRatio': '1:1',
            'images': [data_url('image/png', make_png(18, 18, (9, 9, 9)))],
            'continueFromLast': True,
        })
        self.assertEqual(code, 200)
        ids = meta2['messages'][-2]['imageIds']
        self.assertIn(out_id, ids)
        self.assertEqual(len(ids), 2)
        self.assertTrue(meta2['messages'][-2]['continuedFromLast'])

    def test_visual_annotated_dual_mask(self):
        _load_free_providers()
        from providers.free_proxy import RecordingProvider, _build_visual_annotation
        from providers import FreeRequest
        from image_proxy import load_config

        base = make_png(40, 40)
        paint = make_paint_mask(40, 40)
        ann, has = _build_visual_annotation(base, paint)
        self.assertTrue(has)
        ann_img = Image.open(io.BytesIO(ann)).convert('RGB')
        magenta = 0
        for y in range(40):
            for x in range(40):
                r, g, b = ann_img.getpixel((x, y))
                if r > 200 and b > 200 and g < 100:
                    magenta += 1
        self.assertGreater(magenta, 20)

        cfg_path = ROOT / 'deploy' / 'image-proxy.example.json'
        raw = json.loads(cfg_path.read_text())
        if not raw.get('apiKey'):
            raw = dict(raw)
            raw['apiKey'] = 'recording-key-not-real'
            tmp = Path('/tmp/free-gen-recording-config.json')
            tmp.write_text(json.dumps(raw))
            cfg_path = tmp
        provider = RecordingProvider()
        provider.attach_config(load_config(str(cfg_path)))
        result = provider.generate(FreeRequest(
            prompt='只改涂抹区域',
            ratio='1:1',
            images=(('image/png', base),),
            mask=paint,
            requested_ratio='1:1',
            mask_target_index=0,
        ))
        self.assertEqual(result.maskMode, 'visual-annotated-dual')
        meta = provider.last_request
        self.assertEqual(meta['maskMode'], 'visual-annotated-dual')
        self.assertFalse(meta['hasMask'])
        self.assertIsNone(meta.get('maskBytes'))
        body = meta['body']
        self.assertNotIn(b'name="mask"', body)
        self.assertGreaterEqual(body.count(b'name="image[]"'), 2)
        self.assertIn('LOCAL EDIT', meta['prompt'])
        self.assertIn('#FF00FF', meta['prompt'])

        # Also through HTTP API
        _, conv = self._json('POST', '/api/conversations', {})
        code, meta2 = self._json('POST', f"/api/conversations/{conv['id']}/messages", {
            'text': '局部改亮',
            'aspectRatio': '1:1',
            'images': [data_url('image/png', base)],
            'mask': data_url('image/png', paint),
            'maskImageIndex': 0,
            'continueFromLast': False,
        })
        self.assertEqual(code, 200)
        assistant = meta2['messages'][1]
        self.assertEqual(assistant['status'], 'completed')
        self.assertEqual(assistant['maskMode'], 'visual-annotated-dual')

    def test_static_assets(self):
        for path in ('/free/', '/free/app.js', '/free/style.css'):
            req = urllib.request.Request('http://127.0.0.1:18777' + path)
            with urllib.request.urlopen(req, timeout=5) as res:
                self.assertEqual(res.status, 200)
                body = res.read()
                self.assertGreater(len(body), 100)
        js = Path(FREE / 'static' / 'app.js').read_text()
        self.assertIn('pendingByConvId', js)
        self.assertIn('搜索对话', Path(FREE / 'static' / 'index.html').read_text())
        self.assertNotIn('MAX_ATTACHMENTS = 4', js)

    def test_preview_rejects_generation(self):
        tmp = tempfile.TemporaryDirectory()
        data = Path(tmp.name) / 'data'
        data.mkdir()
        proc = subprocess.Popen(
            [sys.executable, 'server.py', '--preview', '--port', '18778', '--data', str(data)],
            cwd=str(FREE),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            token = None
            for _ in range(50):
                if proc.poll() is not None:
                    raise RuntimeError(proc.stdout.read())
                try:
                    req = urllib.request.Request('http://127.0.0.1:18778/api/session')
                    with urllib.request.urlopen(req, timeout=2) as res:
                        token = json.loads(res.read().decode())['token']
                    break
                except Exception:
                    time.sleep(0.1)
            self.assertIsNotNone(token)
            body = json.dumps({'title': 'x'}).encode()
            req = urllib.request.Request(
                'http://127.0.0.1:18778/api/conversations',
                data=body,
                headers={
                    'Host': '127.0.0.1:18778',
                    'Origin': 'http://127.0.0.1:18778',
                    'X-Session-Token': token,
                    'Content-Type': 'application/json',
                },
                method='POST',
            )
            with urllib.request.urlopen(req, timeout=5) as res:
                created = json.loads(res.read().decode())
            send = json.dumps({'text': '不应成功', 'aspectRatio': '1:1'}).encode()
            req = urllib.request.Request(
                f'http://127.0.0.1:18778/api/conversations/{created["id"]}/messages',
                data=send,
                headers={
                    'Host': '127.0.0.1:18778',
                    'Origin': 'http://127.0.0.1:18778',
                    'X-Session-Token': token,
                    'Content-Type': 'application/json',
                },
                method='POST',
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            err = json.loads(ctx.exception.read().decode())
            self.assertIn('不会假装生成成功', err.get('error', ''))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            tmp.cleanup()

    def test_routing_files_mention_free(self):
        preview = (ROOT / 'scripts' / 'preview-ui.py').read_text()
        self.assertIn("ports['free']", preview)
        self.assertIn('8777', preview)
        supervise = (ROOT / 'deploy' / 'supervise.py').read_text()
        self.assertIn("'/free/'", supervise)
        self.assertIn('free-gen', supervise)

    def test_store_ratio_helpers(self):
        sys.path.insert(0, str(FREE))
        from store import normalize_ratio, ratio_to_size, aspect_from_dimensions
        self.assertEqual(normalize_ratio('auto'), 'auto')
        self.assertEqual(normalize_ratio('8:2'), '4:1')
        with self.assertRaises(ValueError):
            normalize_ratio('9:1')
        self.assertEqual(ratio_to_size('16:9'), '1536x1024')
        self.assertEqual(ratio_to_size('9:16'), '1024x1536')
        self.assertEqual(aspect_from_dimensions(100, 100), '1:1')


if __name__ == '__main__':
    unittest.main()
