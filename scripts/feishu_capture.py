"""Local, bounded screenshot storage. Only decodable PNGs are kept."""

from dataclasses import dataclass
from io import BytesIO
import os
from pathlib import Path
import tempfile
import warnings


@dataclass(frozen=True)
class Snapshot:
    step: str
    name: str


SNAPSHOTS = {
    "evidence_baseline": Snapshot("evidence_baseline", "baseline.png"),
    "evidence_opened": Snapshot("evidence_opened", "opened.png"),
    "evidence_before_usb": Snapshot("evidence_before_usb", "before-usb.png"),
    "evidence_before_guide": Snapshot("evidence_before_guide", "before-guide.png"),
    "evidence_before_restart": Snapshot("evidence_before_restart", "before-restart.png"),
    "evidence_after_recovery": Snapshot("evidence_after_recovery", "after-recovery.png"),
    "evidence_failure": Snapshot("evidence_failure", "failure.png"),
    "evidence_before_close": Snapshot("evidence_before_close", "before-close.png"),
    "evidence_before_screen": Snapshot("evidence_before_screen", "before-screen.png"),
    "evidence_after_screen_failure": Snapshot("evidence_after_screen_failure", "screen-failure.png"),
    "evidence_shot_early": Snapshot("evidence_shot_early", "unverified-early.png"),
    "evidence_shot_late": Snapshot("evidence_shot_late", "unverified-late.png"),
    "shot_early": Snapshot("shot_early", "verification-early.png"),
    "shot_late": Snapshot("shot_late", "verification-late.png"),
}


class CaptureError(Exception):
    def __init__(self, code, text):
        self.code, self.text = code, text
        super().__init__(text)


def validate_png(data):
    try:
        from PIL import Image
    except ImportError:
        raise CaptureError("shot_decoder", "截图校验组件不可用。") from None
    if not (data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"\0\0\0\0IEND\xaeB`\x82")):
        raise CaptureError("shot_invalid", "手机未返回有效的 PNG。")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data), formats=["PNG"]) as image:
                if min(image.size) <= 0 or image.width * image.height > 20_000_000:
                    raise ValueError("invalid dimensions")
                image.verify()
            with Image.open(BytesIO(data), formats=["PNG"]) as image:
                image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise CaptureError("shot_invalid", "手机返回的 PNG 不完整或无法解码。") from None


def save_png(data, directory: Path, step, fallback: Path | None = None):
    name = SNAPSHOTS[step].name
    for candidate in (directory, fallback):
        if candidate is None:
            continue
        temporary = None
        try:
            candidate.mkdir(parents=True, exist_ok=True, mode=0o700)
            path = candidate / name
            with tempfile.NamedTemporaryFile(dir=candidate, prefix=".capture-", delete=False) as file:
                temporary = Path(file.name)
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, path)
            return path
        except OSError:
            pass
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
    raise CaptureError("shot_write", "Mac 无法写入截图目录，请检查存储空间或写入权限。")
