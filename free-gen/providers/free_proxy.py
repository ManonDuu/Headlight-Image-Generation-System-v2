"""Own OpenAI-compatible image client for free-gen.

Reuses deploy/image_proxy.load_config and request_size, but builds its own
multipart. Mask editing uses visual annotated dual-image guidance instead of
the OpenAI mask alpha field (which Cockpit ignores).
"""
from __future__ import annotations

import base64
import io
import json
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from . import FreeRequest, FreeResult

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deploy'))
from image_proxy import ProxyError, curl_binary, load_config, public_diagnostic, request_size  # noqa: E402


MAGENTA = (255, 0, 255, 115)  # ~45% alpha neon magenta
OUTLINE_GREEN = (0, 255, 0, 255)
OUTLINE_MAGENTA = (255, 0, 255, 255)


def _build_visual_annotation(base_png_or_jpeg: bytes, paint_mask_png: bytes) -> tuple[bytes, bool]:
    """Composite a high-contrast annotated reference from a paint mask.

    Returns (annotated_png_bytes, has_paint). Painted regions get a semi-
    transparent magenta fill plus a crisp dual-color outline.
    """
    from PIL import Image, ImageDraw, ImageFilter

    base = Image.open(io.BytesIO(base_png_or_jpeg)).convert('RGBA')
    mask = Image.open(io.BytesIO(paint_mask_png)).convert('RGBA')
    if mask.size != base.size:
        mask = mask.resize(base.size, Image.Resampling.NEAREST)

    alpha = mask.split()[-1]
    # Binary paint mask: alpha > 8 means painted
    paint_bin = alpha.point(lambda a: 255 if a > 8 else 0)
    painted = paint_bin.getbbox() is not None
    if not painted:
        out = io.BytesIO()
        base.convert('RGB').save(out, format='PNG')
        return out.getvalue(), False

    annotated = base.copy()
    overlay = Image.new('RGBA', base.size, (0, 0, 0, 0))
    fill = Image.new('RGBA', base.size, MAGENTA)
    overlay = Image.composite(fill, overlay, paint_bin)

    # Outline via morphological difference
    dilated = paint_bin.filter(ImageFilter.MaxFilter(7))
    eroded = paint_bin.filter(ImageFilter.MinFilter(3))
    # outer ring = dilated - original; inner ring = original - eroded
    outer = ImageChops_subtract(dilated, paint_bin)
    inner = ImageChops_subtract(paint_bin, eroded)

    green_layer = Image.new('RGBA', base.size, OUTLINE_GREEN)
    magenta_layer = Image.new('RGBA', base.size, OUTLINE_MAGENTA)
    overlay = Image.composite(green_layer, overlay, outer)
    overlay = Image.composite(magenta_layer, overlay, inner)

    annotated = Image.alpha_composite(annotated, overlay)
    out = io.BytesIO()
    annotated.convert('RGB').save(out, format='PNG')
    return out.getvalue(), True


def ImageChops_subtract(a, b):
    from PIL import ImageChops
    return ImageChops.subtract(a, b)


def _compose_prompt(request: FreeRequest, resolved_ratio: str, mask_mode: str) -> str:
    parts = []
    context = list(request.context or ())
    if context:
        parts.append('Prior conversation context (oldest first):')
        for i, turn in enumerate(context, 1):
            role = turn.get('role') if isinstance(turn, dict) else 'user'
            text = turn.get('text') if isinstance(turn, dict) else str(turn)
            text = (text or '').strip()
            if not text:
                continue
            parts.append(f'[{i}] {role}: {text}')
        parts.append('---')
    parts.append((request.prompt or '').strip())

    if resolved_ratio and resolved_ratio != '1:1':
        parts.append(
            f'Output aspect ratio guidance: produce an image with aspect ratio {resolved_ratio} '
            f'(width:height). Keep composition framed for this ratio.'
        )
    elif request.requested_ratio == 'auto':
        parts.append('Output aspect ratio guidance: match the primary reference image aspect ratio when possible.')

    if mask_mode == 'visual-annotated-dual':
        parts.insert(
            0,
            'LOCAL EDIT INSTRUCTIONS: Image 1 is the clean original target photo. '
            'Image 2 is the SAME photo with a neon magenta (#FF00FF) semi-transparent fill '
            'and a crisp green/magenta outline marking the ONLY region to modify. '
            'Modify ONLY the highlighted region according to the user request. '
            'Preserve everything outside the highlight exactly. '
            'NEVER leave magenta fill, green outline, or any annotation marks in the final result.',
        )
    return '\n'.join(p for p in parts if p)


def _resolve_size(request: FreeRequest, config_sizes, resolved_ratio: str) -> str | None:
    if request.size:
        return request.size
    # Prefer shared helper with preset-like labels when possible
    try:
        from store import closest_preset_label
        label = closest_preset_label(resolved_ratio)
        return request_size(label if label != 'auto' else '1:1', config_sizes)
    except Exception:
        pass
    # Fallback mapping
    if resolved_ratio == '1:1' or resolved_ratio == 'auto':
        return request_size('1:1', config_sizes) if config_sizes else '1024x1024'
    try:
        w, h = resolved_ratio.split(':')
        wf, hf = float(w), float(h)
        if abs(wf - hf) < 1e-6:
            key = '1:1'
        elif wf > hf:
            key = '16:9'
        else:
            key = '9:16'
        return request_size(key, config_sizes) if config_sizes else {
            '1:1': '1024x1024', '16:9': '1536x1024', '9:16': '1024x1536'
        }[key]
    except Exception:
        return '1024x1024'


def _prepare_images_and_mask(request: FreeRequest) -> tuple[list, str, str]:
    """Return (images_for_multipart, mask_mode, prompt_extra_mode)."""
    images = list(request.images or ())
    mask_mode = 'none'
    if not request.mask:
        return images, mask_mode, mask_mode
    if not images:
        raise RuntimeError('涂抹蒙版需要先有参考图或上一张结果图。')
    idx = request.mask_target_index if request.mask_target_index is not None else request.mask_image_index
    idx = int(idx or 0)
    if idx < 0 or idx >= len(images):
        idx = 0
    target_mime, target_blob = images[idx]
    annotated, has_paint = _build_visual_annotation(target_blob, request.mask)
    if not has_paint:
        # empty paint — treat as text-only edit, still send originals
        return images, 'none', 'none'
    # Reorder: clean target, annotated guide, then other references
    others = [img for i, img in enumerate(images) if i != idx]
    prepared = [(target_mime, target_blob), ('image/png', annotated), *others]
    return prepared, 'visual-annotated-dual', 'visual-annotated-dual'


def _multipart(model, prompt, size, images):
    boundary = '----freegen' + secrets.token_hex(18)
    chunks = []

    def field(name, value):
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )

    def file_field(name, filename, mime, blob):
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
            f'Content-Type: {mime}\r\n\r\n'.encode() + blob + b'\r\n'
        )

    field('model', model)
    field('prompt', prompt)
    if size:
        field('size', size)
    for index, (mime, blob) in enumerate(images, 1):
        ext = 'png' if mime == 'image/png' else 'jpg'
        file_field('image[]', f'input-{index}.{ext}', mime, blob)
    chunks.append(f'--{boundary}--\r\n'.encode())
    return boundary, b''.join(chunks)


def _curl_post(base_url, api_key, url, content_type, body, timeout=180, connect_timeout=15):
    parts = urlsplit(base_url)
    body_path = '/dev/shm/freegen-body.bin' if Path('/dev/shm').is_dir() else '/tmp/freegen-body.bin'
    with open(body_path, 'wb') as fh:
        fh.write(body)
    cmd = [
        curl_binary(),
        '-sS', '-X', 'POST', url,
        '-H', f'Authorization: Bearer {api_key}',
        '-H', f'Content-Type: {content_type}',
        '--data-binary', f'@{body_path}',
        '--connect-timeout', str(connect_timeout),
        '--max-time', str(timeout),
        '-w', '\n%{http_code}',
    ]
    try:
        completed = subprocess.run(cmd, capture_output=True, check=False)
    finally:
        try:
            Path(body_path).unlink(missing_ok=True)
        except Exception:
            pass
    raw = completed.stdout or b''
    if b'\n' not in raw:
        raise ProxyError(f'反代无响应（curl exit {completed.returncode}）')
    body_raw, _, code_raw = raw.rpartition(b'\n')
    try:
        status = int(code_raw.decode().strip() or '0')
    except ValueError:
        status = 0
    return status, body_raw


def _parse_image_response(status, raw, kind) -> FreeResult:
    diag = public_diagnostic({'status': status, 'endpointKind': kind})
    if status < 200 or status >= 300:
        try:
            err = json.loads(raw.decode('utf-8', errors='replace'))
            message = err.get('error', {}).get('message') if isinstance(err.get('error'), dict) else err.get('error')
        except Exception:
            message = raw[:300].decode('utf-8', errors='replace')
        raise ProxyError(message or f'反代返回 HTTP {status}')
    try:
        data = json.loads(raw.decode('utf-8'))
    except Exception as exc:
        raise ProxyError('反代返回无法解析的 JSON') from exc
    items = data.get('data') or []
    if not items:
        raise ProxyError('反代未返回图片')
    item = items[0]
    if item.get('b64_json'):
        blob = base64.b64decode(item['b64_json'])
        mime = 'image/png'
        if blob.startswith(b'\xff\xd8\xff'):
            mime = 'image/jpeg'
    elif item.get('url'):
        raise ProxyError('反代返回了 URL 而非 b64_json，自由生图需要内联图片')
    else:
        raise ProxyError('反代图片字段缺失')
    usage = data.get('usage') if isinstance(data.get('usage'), dict) else {}
    return FreeResult(blob, mime, usage, diag, 'none', kind)


def _build_outbound(request: FreeRequest, config) -> tuple[str, str, bytes, dict]:
    """Shared request construction for live + recording providers.

    Returns (kind, content_type, body, meta_dict). Never includes a mask multipart field.
    """
    images, mask_mode, _ = _prepare_images_and_mask(request)
    resolved_ratio = request.ratio or '1:1'
    size = _resolve_size(request, getattr(config, 'sizes', None), resolved_ratio)
    prompt = _compose_prompt(request, resolved_ratio, mask_mode)
    kind = 'edits' if images else 'generations'
    if kind == 'generations':
        payload = {'model': config.model, 'prompt': prompt}
        if size:
            payload['size'] = size
        body = json.dumps(payload).encode()
        content_type = 'application/json'
        url = config.base_url + '/images/generations'
    else:
        boundary, body = _multipart(config.model, prompt, size, images)
        content_type = f'multipart/form-data; boundary={boundary}'
        url = config.base_url + '/images/edits'
    meta = {
        'kind': kind,
        'url': url,
        'size': size,
        'ratio': resolved_ratio,
        'requestedRatio': request.requested_ratio,
        'prompt': prompt,
        'hasMask': False,  # never send mask field
        'imageCount': len(images),
        'maskMode': mask_mode,
        'contentType': content_type,
        'body': body,
        'maskBytes': None,
        'annotatedDual': mask_mode == 'visual-annotated-dual',
    }
    return kind, content_type, body, meta


class FreeProxyProvider:
    name = 'image-proxy'
    connected = True

    def __init__(self, config):
        self.config = config
        self.model = config.model
        self.last_diagnostic = {}
        self.last_request = None

    def generate(self, request: FreeRequest) -> FreeResult:
        kind, content_type, body, meta = _build_outbound(request, self.config)
        self.last_request = meta
        status, raw = _curl_post(self.config.base_url, self.config.api_key, meta['url'], content_type, body)
        result = _parse_image_response(status, raw, kind)
        result = FreeResult(result.image, result.mime, result.usage, result.diagnostic, meta['maskMode'], kind)
        self.last_diagnostic = result.diagnostic
        return result


class RecordingProvider:
    """Offline provider used by tests: records request shape, returns a tiny PNG."""
    name = 'recording'
    connected = True
    model = 'recording-model'

    def __init__(self):
        self.calls = []
        self.proxy = None
        self.last_request = None

    def attach_config(self, config):
        self.proxy = FreeProxyProvider(config)
        self.model = config.model

    def generate(self, request: FreeRequest) -> FreeResult:
        config = self.proxy.config if self.proxy else None
        if config is None:
            # Minimal stub config for pure unit use
            class _Cfg:
                model = 'recording-model'
                base_url = 'http://127.0.0.1:9'
                sizes = {'1:1': '1024x1024', '16:9': '1536x1024', '9:16': '1024x1536'}
            config = _Cfg()
        kind, content_type, body, meta = _build_outbound(request, config)
        self.last_request = meta
        self.calls.append(meta)
        # Always emit a Pillow-valid PNG (legacy 78-byte fixture breaks on newer Pillow).
        buf = io.BytesIO()
        from PIL import Image as _Image
        _Image.new('RGB', (10, 10), (16, 120, 80)).save(buf, format='PNG')
        blob = buf.getvalue()
        return FreeResult(blob, 'image/png', {}, {'endpointKind': kind, 'recording': True}, meta['maskMode'], kind)
