"""Saved webs: the woven network survives closing the app (DesktopPlaygroundLocal/webs.json) and a change of scale.

A saved web is one connected group of strands. Positions are physical pixels, so they do not depend on the scale.
Each attached node remembers its surface:
  * 'fixed': a point of the room (screen edges, webs ended in mid-air);
  * 'on': an offset from a window edge;
  * 'page': a position in a page or app window.
Windows are recognised by handle AND process (the `token`), because Windows reuses handles: a web never lands on a
different window. No titles or addresses are stored. A web waits until all its surfaces are there (pages are
read a moment after the start); when time is up it is put back with the ends that exist, and the others hang loose.
"""
import math

from desktop import webs as W

VERSION = 1


def _end(e, world, K, token):
    """Saved form of an End, or None for an end that means nothing in another run (skateboards, ...)."""
    if e.frame is not None:
        fr, tk = world.frames.get(e.frame), token(e.frame, None)
        if fr is None or tk is None:
            return None
        # an app window's scroll offset counts from the start of this run: keep the place in the window instead
        sx, sy = (fr[2], fr[3]) if e.frame.startswith('uia:') else (0.0, 0.0)
        return {'page': e.frame, 'token': tk, 'x': round((e.fx - sx) * K, 2), 'y': round((e.fy - sy) * K, 2)}
    if e.key is not None:
        tk = token(e.key[0], e.key[1])
        if tk is None:
            return None
        return {'on': list(e.key), 'token': tk, 'x': round(e.ox * K, 2), 'y': round(e.oy * K, 2)}
    return {'fixed': True}


def snapshot(weaver, world, K, token):
    """[web]; web = {'nodes': [{'x', 'y', 'end', 'wrap'}], 'strands': [[a, b, rest length]]}. Fading pieces and a
    strand still being woven are left out."""
    strands = [s for s in weaver.strands if not s.fade]
    group = {}

    def root(n):
        while group.setdefault(id(n), n) is not n:
            n = group[id(n)]
        return n
    for s in strands:
        a, b = root(s.a), root(s.b)
        if a is not b:
            group[id(b)] = a
    webs, index = {}, {}
    for s in strands:
        web = webs.setdefault(id(root(s.a)), {'nodes': [], 'strands': []})
        ij = []
        for n in (s.a, s.b):
            if id(n) not in index:
                index[id(n)] = len(web['nodes'])
                web['nodes'].append({'x': round(n.x * K, 2), 'y': round(n.y * K, 2),
                                     'end': _end(n.end, world, K, token) if n.end is not None else None,
                                     'wrap': [list(n.wrap[0]), n.wrap[1]] if n.wrap else None})
            ij.append(index[id(n)])
        web['strands'].append(ij + [round(s.length * K, 2)])
    return list(webs.values())


def _resolve(d, x, y, world, K, token):
    """The End of a saved node on today's desktop, or None while (or because) its surface is not there."""
    e = W.End(x, y)
    if 'fixed' in d:
        return e if any(w[0] - 2 <= x <= w[2] + 2 and w[1] - 2 <= y <= w[3] + 2 for w in world.works) else None
    if 'page' in d:
        fr = world.frames.get(d['page'])
        if fr is None or token(d['page'], None) != d['token']:
            return None
        sx, sy = (fr[2], fr[3]) if d['page'].startswith('uia:') else (0.0, 0.0)
        e.frame, e.fx, e.fy = d['page'], d['x'] / K + sx, d['y'] / K + sy
    else:
        src, cid = d['on']
        if world.get((src, cid)) is None or token(src, cid) != d['token']:
            return None
        e.key, e.ox, e.oy = (src, cid), d['x'] / K, d['y'] / K
    return e if e.update(world) else None


def restore(web, weaver, world, K, token, force=False):
    """Put one saved web back. False: a surface is still missing, try again later (never with `force`)."""
    try:
        nodes, held = [], 0
        for d in web['nodes']:
            x, y = float(d['x']) / K, float(d['y']) / K
            if not (math.isfinite(x) and math.isfinite(y)):
                raise ValueError('position')
            end = None
            if d['end'] is not None:
                end = _resolve(d['end'], x, y, world, K, token)
                if end is None and not force:
                    return False
            if end is not None:
                x, y, held = end.x, end.y, held + 1
            n = W.Node(x, y, end)
            if d.get('wrap'):
                n.wrap = (tuple(d['wrap'][0]), int(d['wrap'][1]))
            nodes.append(n)
        strands = [W.Strand(nodes[a], nodes[b], float(length) / K) for a, b, length in web['strands'] if a != b]
        if not all(math.isfinite(s.length) for s in strands):
            raise ValueError('length')
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as e:
        print('ignoring a damaged saved web: %r' % e, flush=True)
        return True
    if held and len(weaver.strands) + len(strands) <= W.MAX_STRANDS:
        weaver.nodes += nodes
        weaver.strands += strands
    return True


def load(data):
    """The webs in a parsed file."""
    if not isinstance(data, dict) or data.get('version') != VERSION or not isinstance(data.get('webs'), list):
        return []
    return [w for w in data['webs'] if isinstance(w, dict)]
