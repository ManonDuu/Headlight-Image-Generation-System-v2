"""Free-gen message orchestration."""
from __future__ import annotations

import secrets
from io import BytesIO

from providers import FreeRequest
from store import (
    aspect_from_dimensions,
    decode_data_url,
    normalize_ratio,
    now,
    ratio_to_size,
    Store,
)


class FreeService:
    def __init__(self, store: Store, provider):
        self.store = store
        self.provider = provider

    def ratios(self):
        from store import PRESET_RATIOS
        return [r for r in PRESET_RATIOS if r != '12:15']

    def _last_result_image(self, meta):
        for msg in reversed(meta.get('messages') or []):
            if msg.get('role') == 'assistant' and msg.get('status') == 'completed' and msg.get('resultImageId'):
                return msg['resultImageId']
        return None

    def _build_context(self, meta, limit=6):
        """Collect up to `limit` prior user/assistant text turns for multi-turn follow-ups."""
        turns = []
        for msg in meta.get('messages') or []:
            role = msg.get('role')
            text = (msg.get('text') or '').strip()
            status = msg.get('status')
            if role == 'user' and text:
                turns.append({'role': 'user', 'text': text[:800]})
            elif role == 'assistant' and status == 'completed' and text:
                # Skip machine-generated mask notes
                if text.startswith('未使用蒙版') or text.startswith('已将涂抹') or text.startswith('局部编辑'):
                    continue
                if text.startswith('LOCAL EDIT') or 'maskMode' in text:
                    continue
                turns.append({'role': 'assistant', 'text': text[:400]})
        return tuple(turns[-limit:])

    def _resolve_ratio(self, requested: str, source_images: list) -> str:
        requested = normalize_ratio(requested)
        if requested != 'auto':
            return requested
        if not source_images:
            return '1:1'
        try:
            from PIL import Image
            mime, blob = source_images[0]
            img = Image.open(BytesIO(blob))
            w, h = img.size
            return aspect_from_dimensions(w, h)
        except Exception:
            return '1:1'

    def send(self, conversation_id: str, payload: dict):
        meta = self.store.get(conversation_id)
        text = (payload.get('text') or '').strip()
        if not text and not payload.get('images') and not payload.get('referenceImageIds') and not payload.get('mask'):
            raise ValueError('请输入描述或附带图片')

        requested_ratio = normalize_ratio(payload.get('aspectRatio') or meta.get('aspectRatio') or 'auto')

        raw_images = payload.get('images') or []
        if not isinstance(raw_images, list):
            raise ValueError('images 必须是数组')

        ref_ids = payload.get('referenceImageIds') or []
        if not isinstance(ref_ids, list):
            raise ValueError('referenceImageIds 必须是数组')

        user_image_ids = []
        source_images = []  # (mime, bytes)
        seen_ids = set()

        # 1) Explicit historical references first (stable order)
        for rid in ref_ids:
            if not rid or rid in seen_ids:
                continue
            mime, blob = self.store.read_image(conversation_id, rid)
            source_images.append((mime, blob))
            user_image_ids.append(rid)
            seen_ids.add(rid)

        # 2) continueFromLast: allow combining with new uploads
        if 'continueFromLast' in payload:
            continue_last = bool(payload.get('continueFromLast'))
        else:
            # Legacy default: continue only when no new uploads and no explicit refs
            continue_last = not bool(raw_images) and not bool(ref_ids)

        continued_id = None
        if continue_last:
            last_id = self._last_result_image(meta)
            if last_id and last_id not in seen_ids:
                mime, blob = self.store.read_image(conversation_id, last_id)
                source_images.append((mime, blob))
                user_image_ids.append(last_id)
                seen_ids.add(last_id)
                continued_id = last_id

        # 3) New uploads
        for item in raw_images:
            mime, blob = decode_data_url(item)
            image_id = self.store.save_image(conversation_id, blob, mime, prefix='user')
            user_image_ids.append(image_id)
            source_images.append((mime, blob))
            seen_ids.add(image_id)

        mask_bytes = None
        mask_image_index = int(payload.get('maskImageIndex') or payload.get('mask_target_index') or 0)
        if payload.get('mask'):
            mime, blob = decode_data_url(payload['mask'])
            if mime != 'image/png':
                # normalize already converts; still require PNG paint canvas
                from store import normalize_image_bytes
                mime, blob = normalize_image_bytes(blob, mime)
            mask_bytes = blob
            if not source_images:
                raise ValueError('涂抹蒙版需要先有参考图或上一张结果图')
            if mask_image_index < 0 or mask_image_index >= len(source_images):
                mask_image_index = 0

        resolved_ratio = self._resolve_ratio(requested_ratio, source_images)
        context = self._build_context(meta)

        user_id = 'u-' + secrets.token_hex(8)
        user_msg = {
            'id': user_id,
            'role': 'user',
            'text': text,
            'createdAt': now(),
            'imageIds': list(user_image_ids),
            'referenceImageIds': list(ref_ids),
            'maskId': None,
            'maskImageIndex': mask_image_index if mask_bytes else None,
            'aspectRatio': requested_ratio,
            'resolvedRatio': resolved_ratio,
            'continuedFromLast': bool(continued_id),
            'continueFromLast': bool(continue_last),
            'inputSnapshot': {
                'text': text,
                'aspectRatio': requested_ratio,
                'imageIds': list(user_image_ids),
                'referenceImageIds': list(ref_ids),
                'continueFromLast': bool(continue_last),
                'maskImageIndex': mask_image_index if mask_bytes else None,
            },
        }
        if mask_bytes is not None:
            user_msg['maskId'] = self.store.save_image(conversation_id, mask_bytes, 'image/png', prefix='mask')
            user_msg['inputSnapshot']['maskId'] = user_msg['maskId']

        assistant_id = 'a-' + secrets.token_hex(8)
        assistant_msg = {
            'id': assistant_id,
            'role': 'assistant',
            'text': '',
            'createdAt': now(),
            'status': 'running',
            'aspectRatio': requested_ratio,
            'resolvedRatio': resolved_ratio,
        }
        self.store.append_messages(conversation_id, [user_msg, assistant_msg], aspect_ratio=requested_ratio)

        request = FreeRequest(
            prompt=text or '请根据参考图继续生成。',
            ratio=resolved_ratio,
            images=tuple(source_images),
            mask=mask_bytes,
            size=ratio_to_size(resolved_ratio),
            requested_ratio=requested_ratio,
            context=context,
            mask_target_index=mask_image_index,
            mask_image_index=mask_image_index,
        )
        try:
            result = self.provider.generate(request)
            result_id = self.store.save_image(conversation_id, result.image, result.mime, prefix='out')
            note = {
                'none': '',
                'visual-annotated-dual': '已按涂抹区域做局部修改。',
                'mask-field': '已按涂抹区域做局部修改。',
                'prompt-local-edit': '按文字要求编辑。',
            }.get(result.maskMode, '')
            patch = {
                'status': 'completed',
                'text': note,
                'resultImageId': result_id,
                'maskMode': result.maskMode,
                'endpointKind': result.endpointKind,
                'diagnostic': result.diagnostic,
            }
            meta = self.store.update_message(conversation_id, assistant_id, patch)
            return meta
        except Exception as exc:
            patch = {
                'status': 'failed',
                'text': str(exc)[:400],
                'error': str(exc)[:400],
            }
            meta = self.store.update_message(conversation_id, assistant_id, patch)
            raise RuntimeError(str(exc)) from None
