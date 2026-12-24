"""Conversation / project / image persistence for free-gen."""
from __future__ import annotations

import base64
import io
import json
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

MAX_IMAGE_BYTES = 25 * 1024 * 1024
PRESET_RATIOS = (
    'auto',
    '1:1',
    '4:5',
    '5:4',
    '3:4',
    '4:3',
    '9:16',
    '16:9',
    '2:3',
    '3:2',
    '12:15',  # legacy alias kept for old conversations
)
RATIOS = PRESET_RATIOS  # backward-compatible export
CUSTOM_RATIO_RE = re.compile(r'^(\d{1,4}):(\d{1,4})$')


def now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def _gcd(a: int, b: int) -> int:
    while b:
        a, b = b, a % b
    return a or 1


def normalize_ratio(value, *, allow_auto=True) -> str:
    """Validate auto / presets / custom W:H (within 1:4 .. 4:1)."""
    if value is None or value == '':
        return 'auto' if allow_auto else '1:1'
    text = str(value).strip()
    if text == 'auto':
        if not allow_auto:
            raise ValueError('不支持的比例')
        return 'auto'
    if text == '12:15':
        return '12:15'
    if text in PRESET_RATIOS:
        return text
    match = CUSTOM_RATIO_RE.fullmatch(text)
    if not match:
        raise ValueError('不支持的比例')
    w = int(match.group(1))
    h = int(match.group(2))
    if w <= 0 or h <= 0:
        raise ValueError('不支持的比例')
    ratio = w / h
    if ratio < 0.25 - 1e-9 or ratio > 4.0 + 1e-9:
        raise ValueError('自定义比例需在 1:4 到 4:1 之间')
    g = _gcd(w, h)
    return f'{w // g}:{h // g}'


def ratio_to_size(ratio: str) -> str:
    """Map a concrete W:H ratio to OpenAI image size."""
    if ratio == 'auto':
        return '1024x1024'
    match = CUSTOM_RATIO_RE.fullmatch(ratio)
    if not match:
        return '1024x1024'
    w = int(match.group(1))
    h = int(match.group(2))
    if w == h:
        return '1024x1024'
    if w > h:
        return '1536x1024'
    return '1024x1536'


def aspect_from_dimensions(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return '1:1'
    g = _gcd(width, height)
    return f'{width // g}:{height // g}'


def normalize_image_bytes(blob: bytes, mime: str | None = None) -> tuple[str, bytes]:
    """Accept common image formats; always verify via Pillow and re-encode."""
    if not isinstance(blob, (bytes, bytearray)) or not blob:
        raise ValueError('图片数据无效')
    if len(blob) > MAX_IMAGE_BYTES:
        raise ValueError(f'单张图片不能超过 {MAX_IMAGE_BYTES // (1024 * 1024)}MB')
    raw = bytes(blob)
    try:
        from PIL import Image
        image = Image.open(io.BytesIO(raw))
        image.load()
        fmt = (image.format or '').upper()
        if fmt in ('JPEG', 'JPG'):
            if image.mode not in ('RGB', 'L'):
                image = image.convert('RGB')
            out = io.BytesIO()
            image.save(out, format='JPEG', quality=92)
            data = out.getvalue()
            if len(data) > MAX_IMAGE_BYTES:
                raise ValueError(f'单张图片不能超过 {MAX_IMAGE_BYTES // (1024 * 1024)}MB')
            return 'image/jpeg', data
        if image.mode not in ('RGB', 'RGBA'):
            image = image.convert('RGBA' if 'A' in image.getbands() else 'RGB')
        out = io.BytesIO()
        image.save(out, format='PNG')
        data = out.getvalue()
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError(f'单张图片不能超过 {MAX_IMAGE_BYTES // (1024 * 1024)}MB')
        return 'image/png', data
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('无法识别图片格式') from exc


def decode_data_url(value: str) -> tuple[str, bytes]:
    if not isinstance(value, str) or not value:
        raise ValueError('图片数据无效')
    if value.startswith('data:'):
        header, _, data = value.partition(',')
        if ';base64' not in header or not data:
            raise ValueError('图片 data URL 无效')
        mime = header[5:].split(';')[0] or 'application/octet-stream'
        blob = base64.b64decode(data, validate=False)
        return normalize_image_bytes(blob, mime)
    blob = base64.b64decode(value, validate=False)
    return normalize_image_bytes(blob)


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.conv_root = self.root / "conversations"
        self.conv_root.mkdir(parents=True, exist_ok=True)
        self.projects_path = self.root / "projects.json"
        self._lock = threading.RLock()
        if not self.projects_path.exists():
            self._write_projects({'version': 1, 'items': []})

    def _folder(self, cid: str) -> Path:
        return self.conv_root / cid

    def _meta_path(self, cid: str) -> Path:
        return self._folder(cid) / "meta.json"

    def _atomic_write(self, path: Path, payload: dict):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + '.tmp')
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(path)

    def _write_projects(self, data: dict):
        self._atomic_write(self.projects_path, data)

    def _read_projects(self) -> dict:
        with self._lock:
            if not self.projects_path.exists():
                data = {'version': 1, 'items': []}
                self._write_projects(data)
                return data
            try:
                data = json.loads(self.projects_path.read_text(encoding='utf-8'))
            except Exception:
                data = {'version': 1, 'items': []}
            if not isinstance(data, dict):
                data = {'version': 1, 'items': []}
            items = data.get('items')
            if not isinstance(items, list):
                data['items'] = []
            return data

    def list_projects(self) -> list:
        data = self._read_projects()
        items = list(data.get('items') or [])
        items.sort(key=lambda p: (p.get('updatedAt') or '', p.get('id') or ''), reverse=True)
        return items

    def create_project(self, name: str) -> dict:
        name = (name or '').strip()[:80] or '未命名项目'
        with self._lock:
            data = self._read_projects()
            item = {
                'id': 'p-' + secrets.token_hex(8),
                'name': name,
                'createdAt': now(),
                'updatedAt': now(),
            }
            data.setdefault('items', []).append(item)
            self._write_projects(data)
            return item

    def update_project(self, pid: str, patch: dict) -> dict:
        with self._lock:
            data = self._read_projects()
            for item in data.get('items') or []:
                if item.get('id') == pid:
                    if 'name' in patch:
                        name = str(patch.get('name') or '').strip()[:80]
                        if not name:
                            raise ValueError('项目名称不能为空')
                        item['name'] = name
                    item['updatedAt'] = now()
                    self._write_projects(data)
                    return item
            raise ValueError('项目不存在')

    def delete_project(self, pid: str) -> dict:
        """Delete project and ungroup its chats (projectId -> null). Never deletes chats."""
        with self._lock:
            data = self._read_projects()
            items = data.get('items') or []
            kept = [p for p in items if p.get('id') != pid]
            if len(kept) == len(items):
                raise ValueError('项目不存在')
            data['items'] = kept
            self._write_projects(data)
            for folder in self.conv_root.iterdir():
                meta_path = folder / 'meta.json'
                if not meta_path.exists():
                    continue
                try:
                    meta = json.loads(meta_path.read_text(encoding='utf-8'))
                except Exception:
                    continue
                if meta.get('projectId') == pid:
                    meta['projectId'] = None
                    meta['updatedAt'] = now()
                    self._atomic_write(meta_path, meta)
            return {'ok': True, 'id': pid}

    def _normalize_meta(self, meta: dict) -> dict:
        meta.setdefault('projectId', None)
        meta.setdefault('titleCustomized', False)
        meta.setdefault('messages', [])
        if not meta.get('aspectRatio'):
            meta['aspectRatio'] = 'auto'
        if not meta.get('title'):
            meta['title'] = '新对话'
        return meta

    def _read(self, cid: str) -> dict:
        path = self._meta_path(cid)
        if not path.exists():
            raise ValueError('对话不存在')
        meta = json.loads(path.read_text(encoding='utf-8'))
        return self._normalize_meta(meta)

    def _write(self, meta: dict):
        cid = meta['id']
        self._atomic_write(self._meta_path(cid), self._normalize_meta(meta))

    def _summary(self, meta: dict) -> dict:
        return {
            'id': meta['id'],
            'title': meta.get('title') or '新对话',
            'aspectRatio': meta.get('aspectRatio') or 'auto',
            'projectId': meta.get('projectId'),
            'createdAt': meta.get('createdAt'),
            'updatedAt': meta.get('updatedAt'),
            'messageCount': len(meta.get('messages') or []),
        }

    def list(self, *, limit=20, offset=0, q="", project_id=None) -> dict:
        limit = max(1, min(int(limit or 20), 100))
        offset = max(0, int(offset or 0))
        query = (q or '').strip().lower()
        items = []
        for folder in self.conv_root.iterdir():
            if not folder.is_dir():
                continue
            meta_path = folder / 'meta.json'
            if not meta_path.exists():
                continue
            try:
                meta = self._normalize_meta(json.loads(meta_path.read_text(encoding='utf-8')))
            except Exception:
                continue
            if project_id == '__none__':
                if meta.get('projectId'):
                    continue
            elif project_id:
                if meta.get('projectId') != project_id:
                    continue
            if query:
                title = (meta.get('title') or '').lower()
                hay = title
                for msg in meta.get('messages') or []:
                    if msg.get('role') == 'user' and msg.get('text'):
                        hay += ' ' + str(msg.get('text')).lower()
                if query not in hay:
                    continue
            items.append(self._summary(meta))
        items.sort(key=lambda m: (m.get('updatedAt') or '', m.get('id') or ''), reverse=True)
        total = len(items)
        page = items[offset: offset + limit]
        return {
            'items': page,
            'total': total,
            'limit': limit,
            'offset': offset,
            'hasMore': offset + limit < total,
        }

    def create(self, title='新对话', aspect_ratio='auto', project_id=None):
        ratio = normalize_ratio(aspect_ratio)
        cid = secrets.token_hex(12)
        folder = self._folder(cid)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'images').mkdir(exist_ok=True)
        if project_id:
            ids = {p['id'] for p in self.list_projects()}
            if project_id not in ids:
                raise ValueError('项目不存在')
        meta = {
            'id': cid,
            'title': (title or '新对话')[:80],
            'titleCustomized': bool(title and title != '新对话'),
            'aspectRatio': ratio,
            'projectId': project_id,
            'createdAt': now(),
            'updatedAt': now(),
            'messages': [],
        }
        self._write(meta)
        return meta

    def get(self, cid: str):
        return self._read(cid)

    def patch(self, cid: str, patch: dict) -> dict:
        with self._lock:
            meta = self._read(cid)
            if 'title' in patch:
                title = str(patch.get('title') or '').strip()[:80]
                if not title:
                    raise ValueError('标题不能为空')
                meta['title'] = title
                meta['titleCustomized'] = True
            if 'projectId' in patch:
                pid = patch.get('projectId')
                if pid in ('', None):
                    meta['projectId'] = None
                else:
                    ids = {p['id'] for p in self.list_projects()}
                    if pid not in ids:
                        raise ValueError('项目不存在')
                    meta['projectId'] = pid
            if 'aspectRatio' in patch and patch.get('aspectRatio') is not None:
                meta['aspectRatio'] = normalize_ratio(patch.get('aspectRatio'))
            meta['updatedAt'] = now()
            self._write(meta)
            return meta

    def delete(self, cid: str):
        folder = self._folder(cid)
        if not folder.exists():
            raise ValueError('对话不存在')
        shutil.rmtree(folder)

    def save_image(self, cid: str, blob: bytes, mime='image/png', prefix='img') -> str:
        mime, blob = normalize_image_bytes(blob, mime)
        folder = self._folder(cid) / 'images'
        folder.mkdir(parents=True, exist_ok=True)
        ext = 'png' if mime == 'image/png' else 'jpg'
        image_id = f'{prefix}-{secrets.token_hex(6)}.{ext}'
        (folder / image_id).write_bytes(blob)
        return image_id

    def image_path(self, cid: str, image_id: str) -> Path:
        if not image_id or "/" in image_id or "\\" in image_id or ".." in image_id:
            raise ValueError('图片不存在')
        path = self._folder(cid) / 'images' / image_id
        if not path.exists():
            raise ValueError('图片不存在')
        return path

    def read_image(self, cid: str, image_id: str):
        path = self.image_path(cid, image_id)
        blob = path.read_bytes()
        mime = 'image/png' if path.suffix.lower() == '.png' else 'image/jpeg'
        return mime, blob

    def append_messages(self, cid: str, messages: list, title=None, aspect_ratio=None):
        with self._lock:
            meta = self._read(cid)
            if aspect_ratio:
                meta["aspectRatio"] = normalize_ratio(aspect_ratio)
            if title:
                meta["title"] = title[:80]
                meta["titleCustomized"] = True
            elif not meta.get('titleCustomized') and (not meta.get('title') or meta['title'] == '新对话'):
                for msg in messages:
                    if msg.get('role') == 'user' and msg.get('text'):
                        meta["title"] = msg["text"].strip().replace("\n", " ")[:36] or "新对话"
                        break
            meta["messages"].extend(messages)
            meta["updatedAt"] = now()
            self._write(meta)
            return meta

    def update_message(self, cid: str, message_id: str, patch: dict):
        with self._lock:
            meta = self._read(cid)
            found = False
            for msg in meta["messages"]:
                if msg.get("id") == message_id:
                    msg.update(patch)
                    found = True
                    break
            if not found:
                raise ValueError("消息不存在")
            meta["updatedAt"] = now()
            self._write(meta)
            return meta

