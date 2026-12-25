"""从定稿 SVG 生成 macOS 图标和 Tk 运行时图标。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
DESIGN = ROOT / "docs" / "product" / "图标"
RESOURCES = ROOT / "飞书闹钟.app" / "Contents" / "Resources"
POINTS = (16, 32, 128, 256, 512)


def main() -> None:
    with TemporaryDirectory(prefix="Feishu Alarm Icon ") as directory:
        temporary = Path(directory)
        raster = temporary / "master.png"
        iconset = temporary / "AppIcon.iconset"
        iconset.mkdir()
        subprocess.run(
            ["/usr/bin/sips", "-s", "format", "png", str(DESIGN / "极光折带.svg"), "--out", str(raster)],
            check=True, capture_output=True,
        )
        with Image.open(raster) as image:
            if image.size != (1024, 1024) or "A" not in image.getbands():
                raise ValueError("图标母稿必须导出为 1024×1024 的透明 PNG")
            for points in POINTS:
                for scale in (1, 2):
                    side = points * scale
                    suffix = "@2x" if scale == 2 else ""
                    image.resize((side, side), Image.Resampling.LANCZOS).save(
                        iconset / f"icon_{points}x{points}{suffix}.png", optimize=True,
                    )
        compiled = temporary / "AppIcon.icns"
        subprocess.run(
            ["/usr/bin/iconutil", "--convert", "icns", "--output", str(compiled), str(iconset)],
            check=True,
        )
        target = DESIGN / iconset.name
        target.mkdir(exist_ok=True)
        RESOURCES.mkdir(exist_ok=True)
        for export in sorted(iconset.glob("*.png")):
            shutil.copyfile(export, target / export.name)
        shutil.copyfile(compiled, RESOURCES / compiled.name)
        shutil.copyfile(iconset / "icon_512x512.png", RESOURCES / "AppIcon.png")


if __name__ == "__main__":
    main()
