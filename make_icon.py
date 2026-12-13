"""Generates the app icon (assets/icon.ico and assets/icon.png). Run by build.bat."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
SIZE = 1024


def draw_icon() -> Image.Image:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))

    # Vertical blue gradient inside a rounded square.
    grad = Image.new("RGBA", (SIZE, SIZE))
    top, bottom = (92, 140, 255), (52, 96, 235)
    gd = ImageDraw.Draw(grad)
    for y in range(SIZE):
        t = y / (SIZE - 1)
        gd.line([(0, y), (SIZE, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
    mask = Image.new("L", (SIZE, SIZE), 0)
    margin = 40
    ImageDraw.Draw(mask).rounded_rectangle([margin, margin, SIZE - margin, SIZE - margin], radius=220, fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    # A light "receipt" bar at the bottom for a bit of character.
    d.rounded_rectangle([250, 720, 774, 772], radius=26, fill=(255, 255, 255, 120))

    font_path = Path("C:/Windows/Fonts/segoeuib.ttf")
    font = ImageFont.truetype(str(font_path), 430) if font_path.exists() else ImageFont.load_default()
    text = "Rs"
    box = d.textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    d.text(((SIZE - w) / 2 - box[0], 390 - h / 2 - box[1]), text, font=font, fill=(255, 255, 255, 255))
    return img


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    img = draw_icon()
    img.resize((256, 256), Image.LANCZOS).save(ASSETS / "icon.png")
    sizes = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
    img.save(ASSETS / "icon.ico", sizes=[(s, s) for s in sizes])
    print("Icon written to", ASSETS)


if __name__ == "__main__":
    main()
