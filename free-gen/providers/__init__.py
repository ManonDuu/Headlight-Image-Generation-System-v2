"""Free-gen providers. Preview never calls a model."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class FreeRequest:
    prompt: str
    ratio: str
    images: tuple = ()  # ((mime, bytes), ...)
    mask: bytes | None = None  # paint PNG; used only for local visual annotation
    size: str | None = None
    requested_ratio: str = 'auto'
    context: tuple = ()  # recent prior turn texts
    mask_target_index: int = 0
    mask_image_index: int = 0  # alias kept for callers


@dataclass(frozen=True)
class FreeResult:
    image: bytes
    mime: str
    usage: dict
    diagnostic: dict
    maskMode: str  # 'none' | 'visual-annotated-dual'
    endpointKind: str  # 'generations' | 'edits'


class PreviewProvider:
    name = 'preview'
    connected = False
    model = None

    def generate(self, request: FreeRequest) -> FreeResult:
        raise RuntimeError('自由生图尚未配置反代，或当前是离线预览模式。页面可浏览，但不会假装生成成功。')


def get_preview():
    return PreviewProvider()
