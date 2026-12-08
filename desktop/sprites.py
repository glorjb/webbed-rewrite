"""Original Webbed sprites, loaded at run time from the user's LOCAL extraction (never copied into the repository).

Default location: %USERPROFILE%\\DesktopPlaygroundLocal\\extracted\\webbed_7679547 (override with env DP_ASSETS or
--assets). Expects sprites.json (UndertaleModTool export metadata) and sprites/<name>_<frame>.png.
"""
import json
import os

DEFAULT_ASSETS = os.path.join(os.path.expanduser('~'), 'DesktopPlaygroundLocal', 'extracted', 'webbed_7679547')

# Skin 0 sprite set (set_spider_skin L15: sprite indices 273, 268, 274, 270, 271, 267 -> names via data.win)
SKIN0 = {'head': 'sSpider_head_shoot', 'head_eat': 'sSpider_head_eat', 'head_top': 'sSpider_head_top',
         'abdomen': 'sSpider_abdomen', 'leg': 'sSpider_leg', 'pedipalp': 'sSpider_pedipalp'}


class Sprite:
    def __init__(self, name, frames, ox, oy):
        self.name, self.frames, self.ox, self.oy = name, frames, ox, oy


def assets_dir(arg=None):
    return arg or os.environ.get('DP_ASSETS') or DEFAULT_ASSETS


def load_sprites(root, names, image_loader):
    """{name: Sprite}; image_loader(path) -> image object (QPixmap in the app)."""
    meta_path = os.path.join(root, 'sprites.json')
    if not os.path.exists(meta_path):
        raise FileNotFoundError('sprite metadata not found: %s (set DP_ASSETS or --assets to the local extraction)'
                                % meta_path)
    with open(meta_path) as f:
        meta = {s['name']: s for s in json.load(f)}
    out = {}
    for n in names:
        m = meta.get(n)
        if m is None:
            raise KeyError('sprite %s missing from %s' % (n, meta_path))
        frames = []
        for i in range(m['frameCount']):
            p = os.path.join(root, 'sprites', '%s_%d.png' % (n, i))
            if not os.path.exists(p):
                raise FileNotFoundError(p)
            frames.append(image_loader(p))
        out[n] = Sprite(n, frames, m['originX'], m['originY'])
    return out
