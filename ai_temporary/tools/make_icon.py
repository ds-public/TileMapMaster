"""アプリのアイコンの PNG から、ショートカット用の .ico を作る。PNG を変えたら実行する。"""

from pathlib import Path

from PIL import Image

SOURCE = Path(__file__).resolve().parents[2] / "tile_map_master" / "gui" / "tile_map_master.png"
SIZES = (16, 24, 32, 48, 64, 96, 128, 256)


def scaled(image, size):
    """整数倍はぼかさずに拡大する。割り切れない寸法は、大きく拡大してから平均して縮める。"""
    side = image.width
    if size % side == 0:
        return image.resize((size, size), Image.Resampling.NEAREST)
    return image.resize((size * 4, size * 4) if size * 4 % side == 0 else (side * 3, side * 3),
                        Image.Resampling.NEAREST).resize((size, size), Image.Resampling.BOX)


def main():
    image = Image.open(SOURCE).convert("RGBA")
    images = [scaled(image, size) for size in SIZES]
    images[-1].save(SOURCE.with_suffix(".ico"), sizes=[item.size for item in images], append_images=images[:-1])


if __name__ == "__main__":
    main()
