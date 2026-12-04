"""生成应用图标（多尺寸 ico）。"""
from pathlib import Path

from PIL import Image, ImageDraw


def rounded(size: int) -> Image.Image:
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 背景：绿色圆角方块 + 轻微渐变
    for y in range(s):
        t = y / max(1, s - 1)
        top = (18, 208, 110)
        bottom = (4, 160, 82)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
        d.line([(0, y), (s, y)], fill=color)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.235), fill=255)
    img.putalpha(mask)

    # 白色对话气泡
    pad = int(s * 0.20)
    bubble = [pad, int(s * 0.22), s - pad, int(s * 0.70)]
    d.rounded_rectangle(bubble, radius=int(s * 0.12), fill=(255, 255, 255, 255))
    tail = [
        (int(s * 0.30), int(s * 0.68)),
        (int(s * 0.30), int(s * 0.80)),
        (int(s * 0.44), int(s * 0.68)),
    ]
    d.polygon(tail, fill=(255, 255, 255, 255))

    # 气泡里的文件行
    green = (7, 178, 92, 255)
    line_h = max(2, int(s * 0.028))
    x0, x1 = int(s * 0.30), int(s * 0.55)
    for i, y in enumerate((0.33, 0.41, 0.49, 0.57)):
        width = x1 if i < 3 else int(s * 0.47)
        d.rounded_rectangle(
            [x0, int(s * y), width, int(s * y) + line_h],
            radius=line_h // 2,
            fill=green,
        )
    # 右侧放大镜
    cx, cy, r = int(s * 0.70), int(s * 0.46), int(s * 0.085)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=green, width=max(2, int(s * 0.026)))
    d.line(
        [(cx + int(r * 0.72), cy + int(r * 0.72)), (cx + int(r * 1.55), cy + int(r * 1.55))],
        fill=green,
        width=max(2, int(s * 0.03)),
    )
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    out = Path(__file__).resolve().parent.parent / "brand"
    out.mkdir(exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [rounded(size) for size in sizes]
    images[-1].save(out / "app.ico", sizes=[(s, s) for s in sizes])
    images[-1].save(out / "app.png")
    print("icon ->", out / "app.ico")


if __name__ == "__main__":
    main()
