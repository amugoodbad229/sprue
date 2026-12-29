"""Which way up a part is strongest, from its shape alone.

Layers hold on to each other about half as well as the plastic holds inside a layer (`BOND`). So we load the part in every way that
stretches, shears, bends or twists it as a whole, compute the stresses, and ask of each way up how much of that load is left when
the pull across the layers may only be `BOND` of what it may be along them. METHOD.md says where this comes from.
"""
import contextlib
import hashlib
import itertools
import os
import tempfile
from pathlib import Path

import numpy as np

from . import mesh

BOND = 0.5  # upright against flat: PETG 0.49, ABS 0.55, PLA 0.23 to 0.63 (Mukras and Omar 2027)
PEAK = 10  # how much the highest stresses count over the rest
LOW = 0.2  # of the highest stress: what lies under it breaks nothing
CORNERS = np.array(list(itertools.product((0, 1), repeat=3)))


def grid(tris, cells, fine=3):
    """The part in equal blocks, close to cubes: (their size, their lowest corner, index of each (n, 3), how full each is)."""
    low, high = tris.min((0, 1)), tris.max((0, 1))
    count = np.maximum(np.round((high - low) / max((abs(mesh.volume(tris)) / cells) ** (1 / 3), (high - low).max() / 400)), 1).astype(int)
    size = (high - low) / count
    step = size[:2] / fine
    a, b, c = np.moveaxis(tris, 1, 0)
    turn = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    keep = abs(turn) > 1e-12
    a, b, c, turn = a[keep], b[keep], c[keep], turn[keep]
    shift = low[:2] + step * np.array([0.4871, 0.5137])  # a little off the middle, so that a line seldom meets an edge
    flat = np.stack([a[:, :2], b[:, :2], c[:, :2]])
    first = np.ceil((flat.min(0) - shift) / step).astype(int)
    wide = np.maximum(np.floor((flat.max(0) - shift) / step).astype(int) - first + 1, 0)
    ways, heights = [], []
    ends = np.cumsum(wide.prod(1))
    for part in np.split(np.arange(len(a)), np.searchsorted(ends, np.arange(4e6, ends[-1] if len(ends) else 0, 4e6))):
        n = wide[part].prod(1)
        at = np.repeat(part, n)
        k = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
        spot = first[at] + np.stack([k // np.maximum(wide[at, 1], 1), k % np.maximum(wide[at, 1], 1)], 1)
        p = spot * step + shift
        side = lambda u, v: ((v[at, 0] - u[at, 0]) * (p[:, 1] - u[at, 1]) - (v[at, 1] - u[at, 1]) * (p[:, 0] - u[at, 0])) / turn[at]
        wa, wb, wc = side(b, c), side(c, a), side(a, b)
        met = (wa >= 0) & (wb >= 0) & (wc > 0)
        ways.append(spot[met, 0] * (count[1] * fine + 1) + spot[met, 1])
        heights.append((wa * a[at, 2] + wb * b[at, 2] + wc * c[at, 2])[met])
    way, height = np.concatenate(ways), np.concatenate(heights)
    order = np.lexsort((height, way))
    way, height = way[order], np.clip((height[order] - low[2]) / size[2], 0, count[2])
    many = np.unique(way, return_counts=True)[1]
    good = np.repeat(many % 2 == 0, many)  # a line through a gap in the surface is left out
    way, height = way[good][::2], height[good].reshape(-1, 2)
    first, last = np.floor(height[:, 0]).astype(int), np.floor(height[:, 1]).astype(int)
    n = last - first + 1
    at = np.repeat(np.arange(len(way)), n)
    layer = first[at] + np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
    long = np.minimum(height[at, 1], layer + 1) - np.maximum(height[at, 0], layer)
    x, y = way[at] // (count[1] * fine + 1) // fine, way[at] % (count[1] * fine + 1) // fine
    full = np.bincount(np.ravel_multi_index((x, y, layer), count + 1), long / fine ** 2, np.prod(count + 1))
    solid = np.flatnonzero(full > 0.1)
    return size, low, np.stack(np.unravel_index(solid, count + 1), 1), np.minimum(full[solid], 1)


def _brick(size, poisson=0.35):
    """(stiffness of a block of modulus 1 (24, 24), its stress at 8 points inside (8, 6, 24)). Three extra modes let it bend (Wilson, Taylor)."""
    lame, shear = poisson / (1 + poisson) / (1 - 2 * poisson), 0.5 / (1 + poisson)
    law = np.diag([2 * shear] * 3 + [shear] * 3)
    law[:3, :3] += lame
    sign = 2 * CORNERS - 1

    def strain(slopes):
        out = np.zeros((6, 3 * len(slopes)))
        for k, (x, y, z) in enumerate(slopes / size):
            out[:, 3 * k:3 * k + 3] = [[x, 0, 0], [0, y, 0], [0, 0, z], [y, x, 0], [0, z, y], [z, 0, x]]
        return out
    seen = []
    for p in sign / 3 ** 0.5:
        grow = 1 + sign * p
        seen.append(np.hstack([strain(np.stack([sign[:, i] * grow[:, (i + 1) % 3] * grow[:, (i + 2) % 3] / 4 for i in range(3)], 1)), strain(np.diag(-4 * p))]))
    all_ = sum(b.T @ law @ b for b in seen) * np.prod(size) / 8
    inner = -np.linalg.solve(all_[24:, 24:], all_[24:, :24])
    return all_[:24, :24] + all_[:24, 24:] @ inner, np.stack([law @ (b[:, :24] + b[:, 24:] @ inner) for b in seen])


def _whole(spots, mass):
    """15 loads that stretch, shear, bend and twist the part as a whole: (3 n, 15), each with forces that add up to 1."""
    spots = spots - mass @ spots
    axes = np.linalg.eigh(np.einsum("i,ij,ik->jk", mass, spots, spots))[1].T
    far = spots @ axes.T
    far /= abs(far).max(0)
    loads = [far[:, a, None] * axes[a] for a in range(3)]
    loads += [far[:, a, None] * axes[b] + far[:, b, None] * axes[a] for a, b in ((0, 1), (1, 2), (2, 0))]
    loads += [far[:, a, None] ** 2 * axes[b] for a in range(3) for b in range(3) if a != b]
    loads += [far[:, a, None] * np.cross(axes[a], spots) for a in range(3)]
    # Only what deforms the part is left: no push and no spin as a whole. So nothing has to hold it.
    rigid = np.concatenate([np.tile(np.eye(3), (len(spots), 1, 1)), np.stack([np.cross(np.eye(3)[k], spots) for k in range(3)], 2)], 2).reshape(-1, 6)
    weight = np.repeat(mass, 3)
    f = np.stack(loads, 2).reshape(-1, len(loads))
    f -= rigid @ np.linalg.solve(rigid.T @ (weight[:, None] * rigid), rigid.T @ (weight[:, None] * f))
    f *= weight[:, None]
    return f / np.linalg.norm(f.reshape(-1, 3, f.shape[1]), axis=1).sum(0)


def stresses(tris, cells=1500, case=None):
    """Stresses in the part under 15 loads of the same size, both ways round: (n, 6) as xx yy zz xy yz zx.

    `case` puts one real load in their place: a function of the points (n, 3) in mm that returns (force on each, which are held).
    """
    size, low, index, full = grid(tris, cells)
    room = index.max(0) + 2
    nodes, corner = np.unique(np.ravel_multi_index(np.moveaxis(index[:, None] + CORNERS, 2, 0), room), return_inverse=True)
    corner = corner.reshape(-1, 8)
    spots = low + size * np.stack(np.unravel_index(nodes, room), 1)
    held = np.zeros(len(nodes), bool)
    mass = np.bincount(corner.ravel(), np.repeat(full, 8), len(nodes))
    if case:
        f, held = case(spots)
        f = f.reshape(-1, 1)
    else:
        f = _whole(spots, mass / mass.sum())
    stiff, seen = _brick(size)
    place = (3 * corner[..., None] + np.arange(3)).reshape(-1, 24)
    order = np.argsort(place.ravel(), kind="stable")
    starts = np.searchsorted(place.ravel()[order], np.arange(3 * len(nodes)))

    def push(u):
        return np.add.reduceat(((u[place].transpose(0, 2, 1) @ stiff) * full[:, None, None]).transpose(0, 2, 1).reshape(-1, u.shape[1])[order], starts)
    scale = np.add.reduceat((full[:, None] * np.diag(stiff)).ravel()[order], starts)[:, None] ** -0.5
    scale[np.repeat(held, 3)] = 0
    # All loads at once: every one of them profits from the directions the others found (block conjugate gradients, Dubrulle 2001).
    rest, left = np.linalg.qr(scale * f)
    u, way, first = np.zeros_like(f), rest, np.linalg.norm(left, axis=0)
    for _ in range(600):
        pushed = scale * push(scale * way) + 1e-7 * way  # with a trace of a spring on every point, for parts in several pieces
        step = np.linalg.pinv(way.T @ pushed, hermitian=True)
        u += way @ (step @ left)
        rest, back = np.linalg.qr(rest - pushed @ step)
        way, left = rest + way @ back.T, back @ left
        if (np.linalg.norm(left, axis=0) < 1e-3 * first).all():
            break
    u *= scale
    some = np.einsum("gij,ejl->eigl", seen, u[place], optimize=True)
    # A block that is hardly filled tells little about the stress in it.
    some = some[full > 0.3].transpose(0, 2, 3, 1).reshape(-1, 6)
    return some if case else np.concatenate([some, -some])


def remembered(tris):
    """`stresses`, kept for a while: a part that is being turned on the screen is asked about again and again."""
    file = Path(tempfile.gettempdir()) / "sprue" / f"{hashlib.sha256(Path(__file__).read_bytes() + np.round(tris, 4).tobytes()).hexdigest()[:32]}.npy"
    try:
        return np.load(file)
    except (OSError, ValueError):
        pass
    out = stresses(tris)
    rough = np.abs(out).max(1)
    out = out[rough > LOW * rough.max()].astype(np.float32)
    with contextlib.suppress(OSError):  # another sprue may be doing the same; without the file it is only computed again
        file.parent.mkdir(exist_ok=True)
        draft = file.with_suffix(f".{os.getpid()}")
        with draft.open("wb") as f:
            np.save(f, out)
        draft.replace(file)
        for old in sorted(file.parent.iterdir(), key=lambda f: f.stat().st_mtime)[:-20]:
            old.unlink()
    return out


def kept(stress, ups):
    """For each direction that looks up (k, 3), the share of its strength the part keeps with layers across that direction."""
    tensor = stress[:, [0, 3, 5, 3, 1, 4, 5, 4, 2]].reshape(-1, 3, 3)
    rough = np.abs(stress).max(1)
    tensor = tensor[rough > LOW * rough.max()].astype(float)
    main = np.maximum(np.linalg.eigvalsh(tensor)[:, 2], 0)
    out = []
    for up in np.atleast_2d(ups):
        pull = tensor @ up
        across = pull @ up
        # Layers that are pressed together do not come apart; layers that slide or are pulled do.
        layer = np.sqrt(np.maximum((pull ** 2).sum(1) - across ** 2, 0) + np.maximum(across, 0) ** 2) / BOND
        out.append(np.maximum(main, layer))
    out, top = np.array(out), main.max()
    return ((main / top) ** PEAK).sum() ** (1 / PEAK) / ((out / top) ** PEAK).sum(1) ** (1 / PEAK)
