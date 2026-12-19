"""BiggieConnect app icon — a bold red rounded tile with two linked white
screens. Drawn in code so the window, tray and a generated .ico all match.
"""
from PIL import Image, ImageDraw

RED = (226, 38, 38, 255)
WHITE = (255, 255, 255, 255)


def make_image(size=256):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = size * 0.05
    d.rounded_rectangle([pad, pad, size - pad, size - pad],
                        radius=size * 0.22, fill=RED)
    lw = max(2, int(size * 0.04))
    w, h = size * 0.30, size * 0.22
    # back screen
    d.rounded_rectangle([size * 0.28, size * 0.29, size * 0.28 + w, size * 0.29 + h],
                        radius=size * 0.04, outline=WHITE, width=lw)
    # front screen (overlapping = "linked")
    d.rounded_rectangle([size * 0.42, size * 0.47, size * 0.42 + w, size * 0.47 + h],
                        radius=size * 0.04, outline=WHITE, width=lw)
    return img


def save_ico(path="icon.ico"):
    make_image(256).save(
        path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    save_ico()
    print("wrote icon.ico")
