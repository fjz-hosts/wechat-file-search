"""生成 ChatSeek 应用图标（微信 + QQ 双气泡，多尺寸 ico）。"""
from pathlib import Path

from PIL import Image, ImageDraw


def rounded(size: int) -> Image.Image:
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 背景：绿 → 青 渐变圆角方块（微信绿 + QQ 蓝）
    for y in range(s):
        t = y / max(1, s - 1)
        top = (10, 206, 112)
        bottom = (9, 142, 168)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
        d.line([(0, y), (s, y)], fill=color)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.235), fill=255)
    img.putalpha(mask)

    # 后面的大气泡（微信绿白）
    back = [int(s * 0.13), int(s * 0.18), int(s * 0.63), int(s * 0.55)]
    d.rounded_rectangle(back, radius=int(s * 0.105), fill=(255, 255, 255, 255))
    d.polygon(
        [
            (int(s * 0.22), int(s * 0.53)),
            (int(s * 0.22), int(s * 0.68)),
            (int(s * 0.37), int(s * 0.53)),
        ],
        fill=(255, 255, 255, 255),
    )
    # 前面的小气泡（QQ 蓝）
    front = [int(s * 0.36), int(s * 0.40), int(s * 0.87), int(s * 0.71)]
    d.rounded_rectangle(front, radius=int(s * 0.095), fill=(150, 226, 255, 255))
    d.polygon(
        [
            (int(s * 0.76), int(s * 0.69)),
            (int(s * 0.76), int(s * 0.82)),
            (int(s * 0.62), int(s * 0.69)),
        ],
        fill=(150, 226, 255, 255),
    )

    # 气泡里的三条消息线（深绿）
    ink = (4, 128, 82, 255)
    line_h = max(2, int(s * 0.026))
    for i, y in enumerate((0.27, 0.35, 0.43)):
        x1 = int(s * 0.52) if i < 2 else int(s * 0.43)
        d.rounded_rectangle(
            [int(s * 0.22), int(s * y), x1, int(s * y) + line_h],
            radius=line_h // 2,
            fill=ink,
        )

    # 右下角放大镜（白色，压在蓝色气泡上）
    cx, cy, r = int(s * 0.76), int(s * 0.60), int(s * 0.072)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(255, 255, 255, 255), width=max(2, int(s * 0.024)))
    d.line(
        [(cx + int(r * 0.70), cy + int(r * 0.70)), (cx + int(r * 1.55), cy + int(r * 1.55))],
        fill=(255, 255, 255, 255),
        width=max(2, int(s * 0.028)),
    )
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    out = root / "brand"
    out.mkdir(exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [rounded(size) for size in sizes]
    images[-1].save(out / "app.ico", sizes=[(s, s) for s in sizes])
    images[-1].save(out / "app.png")
    # 安装器 / 窗口图标
    build = root / "desktop" / "electron" / "build"
    build.mkdir(parents=True, exist_ok=True)
    images[-1].save(build / "icon.ico", sizes=[(s, s) for s in sizes])
    # 登录页大图 512
    assets = root / "desktop" / "electron" / "src" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    rounded(512).save(assets / "app.png")
    print("icon ->", out / "app.ico")


if __name__ == "__main__":
    main()
