"""Convert the approved artwork to standard macOS icon sizes without redesigning it."""
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def main():
    source = ROOT/'assets/app-icon.png'
    with tempfile.TemporaryDirectory(prefix='dingcode-icon-') as temp:
        iconset = Path(temp)/'AppIcon.iconset'
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                name = f'icon_{size}x{size}'+('@2x' if scale == 2 else '')+'.png'
                subprocess.run(['sips', '-z', str(size*scale), str(size*scale),
                                str(source), '--out', str(iconset/name)],
                               check=True, stdout=subprocess.DEVNULL)
        subprocess.run(['iconutil', '-c', 'icns', str(iconset), '-o',
                        str(ROOT/'assets/AppIcon.icns')], check=True)
    print(ROOT/'assets/AppIcon.icns')


if __name__ == '__main__':
    main()
