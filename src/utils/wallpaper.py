"""Set a durable Windows desktop background from a local image."""
import ctypes
import os
import uuid
from pathlib import Path

from PIL import Image, ImageOps


WALLPAPER_STYLES = {
    'Remplir': ('10', '0'),
    'Ajuster': ('6', '0'),
    'Étirer': ('2', '0'),
    'Mosaïque': ('0', '1'),
    'Centrer': ('0', '0'),
    'Étendre sur les écrans': ('22', '0'),
}


def wallpaper_image(path):
    with Image.open(path) as opened:
        image = ImageOps.exif_transpose(opened).convert('RGBA')
    background = Image.new('RGB', image.size, 'black')
    background.paste(image, mask=image.getchannel('A'))
    return background


def set_wallpaper(path, style):
    import winreg

    values = WALLPAPER_STYLES[style]
    folder = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'TABaTAB Cash' / 'Wallpaper'
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / f'wallpaper-{uuid.uuid4().hex}.bmp'
    wallpaper_image(path).save(destination, 'BMP')
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Control Panel\Desktop', 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
            old = {}
            for name in ('WallpaperStyle', 'TileWallpaper'):
                try:
                    old[name] = winreg.QueryValueEx(key, name)
                except FileNotFoundError:
                    old[name] = None
            try:
                for name, value in zip(old, values):
                    winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
                set_background = ctypes.WinDLL('user32', use_last_error=True).SystemParametersInfoW
                set_background.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint]
                set_background.restype = ctypes.c_int
                if not set_background(0x0014, 0, str(destination), 0x0001 | 0x0002):
                    raise ctypes.WinError(ctypes.get_last_error())
            except OSError:
                for name, previous in old.items():
                    if previous is None:
                        try:
                            winreg.DeleteValue(key, name)
                        except FileNotFoundError:
                            pass
                    else:
                        winreg.SetValueEx(key, name, 0, previous[1], previous[0])
                raise
    except OSError:
        destination.unlink(missing_ok=True)
        raise
    return destination
