"""Marker Board: a talking-head whiteboard explainer. Black marker handwriting writes on as the words are spoken,
key words get a red hand-drawn underline or circle, arrows point at things, and the video cuts to a full white board
for titles and lists.

Look lives in tokens.json (colors, font, `board` timing). Sizes are written for 1280x720 and multiplied by u.
Signature: fn(ctx, beat, props, t, out, S) -> frame. Overlay components only draw inside their layout box, so they
never touch the protected presenter region.
"""
from __future__ import annotations

import zlib

import cv2
import numpy as np

from renderer.gfx import clamp, ease_out, hexc, over, smoother, text_sprite, text_width, wrap

REG, BOLD = 500, 700  # Caveat weight axis runs 400-700


# ---------- tokens ----------
def _c(ctx, name):
    return ctx.tokens["colors"][name]


def _b(ctx, name, default):
    return ctx.tokens.get("board", {}).get(name, default)


def _seed(*parts) -> int:
    return zlib.crc32("|".join(str(p) for p in parts).encode())


def _env(ctx, beat, t):
    """Quick cut-like fade at the beat edges."""
    mv = ctx.tokens["motion"]
    a, e = beat["start"], beat["end"]
    return min(smoother((t - a) / (mv["enter_frames"] / ctx.fps)), smoother((e - t) / (mv["exit_frames"] / ctx.fps)))


def _line_dur(ctx, text):
    n = len(text.replace("**", ""))
    return clamp(n / _b(ctx, "write_chars_per_s", 24), _b(ctx, "min_line_s", 0.25), _b(ctx, "max_line_s", 0.9))


# ---------- hand-drawn strokes ----------
def _wobble(pts, seed, amp):
    """Perpendicular low-frequency jitter so lines look drawn by hand (deterministic per seed)."""
    pts = np.asarray(pts, np.float32)
    if len(pts) < 3 or amp <= 0:
        return pts
    rng = np.random.default_rng(seed)
    d = np.gradient(pts, axis=0)
    nrm = np.stack([-d[:, 1], d[:, 0]], 1)
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-6)
    s = np.linspace(0, 1, len(pts))
    f1, f2, p1, p2 = rng.uniform(1.2, 2.2), rng.uniform(3.0, 5.0), rng.uniform(0, 6.28), rng.uniform(0, 6.28)
    off = amp * (0.7 * np.sin(f1 * 6.28 * s + p1) + 0.3 * np.sin(f2 * 6.28 * s + p2))
    return pts + nrm * off[:, None]


def _line_pts(x0, y0, x1, y1, n=40):
    s = np.linspace(0, 1, n)[:, None]
    return np.hstack([x0 + (x1 - x0) * s, y0 + (y1 - y0) * s])


def _ellipse_pts(cx, cy, rx, ry, seed, n=90):
    """A loose loop that overshoots its start, like circling a word on a whiteboard."""
    rng = np.random.default_rng(seed)
    a0 = np.deg2rad(rng.uniform(190, 230))
    a = a0 + np.linspace(0, np.deg2rad(385), n)
    grow = np.linspace(0.97, 1.07, n)
    return np.stack([cx + rx * grow * np.cos(a), cy + ry * grow * np.sin(a)], 1)


def _bezier(p0, p1, p2, n=50):
    s = np.linspace(0, 1, n)[:, None]
    return (1 - s) ** 2 * np.asarray(p0) + 2 * (1 - s) * s * np.asarray(p1) + s ** 2 * np.asarray(p2)


def _partial(pts, prog):
    """The first `prog` fraction of a polyline, by length."""
    if prog >= 1:
        return pts
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    cum = np.concatenate([[0], np.cumsum(seg)])
    L = cum[-1] * clamp(prog)
    k = int(np.searchsorted(cum, L))
    if k <= 0:
        return pts[:1]
    f = (L - cum[k - 1]) / max(seg[k - 1], 1e-6)
    return np.vstack([pts[:k], pts[k - 1] + (pts[k] - pts[k - 1]) * f])


def _stroke(out, pts, prog, color, width, alpha=1.0):
    """Draw part of a path as a round-capped marker stroke."""
    if prog <= 0 or alpha <= 0.001:
        return
    p = _partial(np.asarray(pts, np.float32), prog)
    if len(p) < 2:
        return
    w = max(1, int(round(width)))
    x0, y0 = np.floor(p.min(0) - w * 2).astype(int)
    x1, y1 = np.ceil(p.max(0) + w * 2).astype(int)
    H, W = out.shape[:2]
    x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, W), min(y1, H)
    if x1 <= x0 or y1 <= y0:
        return
    m = np.zeros((y1 - y0, x1 - x0), np.uint8)
    q = np.round((p - [x0, y0]) * 16).astype(np.int32)
    cv2.polylines(m, [q], False, 255, w, cv2.LINE_AA, 4)
    for end in (q[0], q[-1]):
        cv2.circle(m, (int(end[0]), int(end[1])), int(w * 8), 255, -1, cv2.LINE_AA, 4)
    a = (m.astype(np.float32) / 255 * alpha)[..., None]
    region = out[y0:y1, x0:x1]
    out[y0:y1, x0:x1] = region * (1 - a) + hexc(color) * a


def _arrow(out, x0, y0, x1, y1, prog, color, width, seed, bend=0.18, alpha=1.0):
    dx, dy = x1 - x0, y1 - y0
    mid = (x0 + dx / 2 - dy * bend, y0 + dy / 2 + dx * bend)
    shaft = _bezier((x0, y0), mid, (x1, y1))
    _stroke(out, _wobble(shaft, seed, width * 0.25), min(prog / 0.8, 1), color, width, alpha)
    if prog > 0.8:
        hp = (prog - 0.8) / 0.2
        d = shaft[-1] - shaft[-6]
        ang = np.arctan2(d[1], d[0])
        L = width * 4.2
        for s in (-1, 1):
            a = ang + np.pi + s * np.deg2rad(32)
            _stroke(out, _line_pts(x1, y1, x1 + L * np.cos(a), y1 + L * np.sin(a), 8), hp, color, width, alpha)


def _rect_pts(x, y, w, h, seed, amp):
    """Hand-drawn box: four slightly wobbly sides with small overshoots at the corners."""
    o = amp * 2.5
    sides = [(x - o, y, x + w + o, y), (x + w, y - o, x + w, y + h + o), (x + w + o, y + h, x - o, y + h), (x, y + h + o, x, y - o)]
    return [_wobble(_line_pts(*s, 30), seed + i, amp) for i, s in enumerate(sides)]


# ---------- handwriting ----------
def _write(ctx, out, text, size, x, y, t, start, color=None, anchor="lt", alpha=1.0, underline=True, weight=REG):
    """Write one line on, left to right, starting at `start`. `**word**` is bold and gets a red underline once written.
    Returns (width, height) of the line in pixels."""
    u = ctx.kit.u
    size = int(round(size))
    rgba, pad = text_sprite(text, size, weight, color or _c(ctx, "text"), 0.0, False, BOLD, "left", 0, 1.25, "regular")
    h, w = rgba.shape[:2]
    tw, th = w - 2 * pad, h - 2 * pad
    ox = {"l": 0, "c": -tw / 2, "r": -tw}[anchor[0]]
    oy = {"t": 0, "m": -th / 2, "b": -th}[anchor[1]]
    lx, ly = x + ox, y + oy
    dur = _line_dur(ctx, text)
    prog = clamp((t - start) / dur)
    if prog <= 0 or alpha <= 0.001:
        return tw, th
    if prog < 1:
        edge = pad + tw * prog
        soft = max(4.0, 10 * u)
        xs = np.arange(w, dtype=np.float32)
        ramp = np.clip((edge - xs) / soft + 0.5, 0, 1)
        rgba = rgba.copy()
        rgba[..., 3] *= ramp[None, :]
    over(out, rgba, lx - pad, ly - pad, alpha)
    if underline and "**" in text:
        parts = text.split("**")
        cursor = 0.0
        for i, p in enumerate(parts):
            pw = text_width(p, size, BOLD if i % 2 else weight, BOLD) if p else 0.0
            if i % 2 and p:
                done = (cursor + pw) / max(tw, 1)
                up = clamp((t - (start + dur * done)) / 0.22)
                if up > 0:
                    yy = ly + th * 0.98
                    pts = _wobble(_line_pts(lx + cursor - 0.06 * pw, yy, lx + cursor + pw * 1.06, yy - 0.04 * th, 30), _seed(text, i), 1.2 * u)
                    _stroke(out, pts, ease_out(up), _c(ctx, "accent"), _b(ctx, "stroke_px", 4.5) * u, alpha)
            cursor += pw
    return tw, th


def _clip_to(out, drawn, box):
    """Keep only what was drawn inside box (x, y, w, h); everything else stays as `out`."""
    x, y, w, h = (int(round(v)) for v in box)
    H, W = out.shape[:2]
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
    res = out.copy()
    if x1 > x0 and y1 > y0:
        res[y0:y1, x0:x1] = drawn[y0:y1, x0:x1]
    return res


def _panel(ctx, out, x, y, w, h, seed, alpha):
    """White board panel with a marker outline, for busy backgrounds. Drawn flat (no shadow) so it stays in its box."""
    if alpha <= 0.001:
        return
    u = ctx.kit.u
    xi, yi, wi, hi = int(round(x)), int(round(y)), int(round(w)), int(round(h))
    region = out[max(yi, 0):yi + hi, max(xi, 0):xi + wi]
    region[:] = region * (1 - alpha) + hexc(_c(ctx, "panel")) * alpha
    for side in _rect_pts(x + 3 * u, y + 3 * u, w - 6 * u, h - 6 * u, seed, 0.9 * u * _b(ctx, "wobble", 1.0)):
        _stroke(out, side, 1.0, _c(ctx, "panel_line"), 2.6 * u, alpha)


def _board(ctx):
    return ctx.ground()


def _number(ctx, out, cx, cy, r, label, t, start, alpha):
    """Hand-drawn circled number."""
    u = ctx.kit.u
    p = clamp((t - start) / 0.25)
    if p <= 0:
        return
    _stroke(out, _ellipse_pts(cx, cy, r, r * 0.92, _seed(label, cx)), ease_out(p), _c(ctx, "accent"), 3.2 * u, alpha)
    _write(ctx, out, label, r * 1.5, cx, cy - r * 0.08, t, start, anchor="cm", alpha=alpha, underline=False, weight=BOLD)


def _fullscreen(ctx, beat, t, out, card):
    k = _env(ctx, beat, t)
    if k <= 0:
        return out
    return card if k >= 0.999 else out * (1 - k) + card * k


# ---------- FULLSCREEN_MOTION ----------
def board_title(ctx, beat, props, t, out, S):
    u, W, H = ctx.kit.u, ctx.W, ctx.H
    card = _board(ctx)
    cue = props.get("cue", beat["start"] + 0.15)
    size = 92 * u
    lines = []
    for chunk in props["title"].split("\n"):
        lines += wrap(chunk, int(round(size)), BOLD, W * 0.8, BOLD)
    lh = size * 1.05
    cy = H * (0.42 if props.get("key") else 0.5)
    start = cue
    for i, line in enumerate(lines):
        _write(ctx, card, line, size, W / 2, cy + (i - (len(lines) - 1) / 2) * lh, t, start, anchor="cm", weight=BOLD)
        start += _line_dur(ctx, line)
    if props.get("key"):
        ky = cy + len(lines) / 2 * lh + 46 * u
        kw, kh = _write(ctx, card, props["key"], 60 * u, W / 2, ky, t, start + 0.1, color=_c(ctx, "accent"), anchor="cm", underline=False, weight=BOLD)
        up = clamp((t - (start + 0.1 + _line_dur(ctx, props["key"]))) / 0.3)
        if up > 0:
            pts = _wobble(_line_pts(W / 2 - kw * 0.55, ky + kh * 0.62, W / 2 + kw * 0.55, ky + kh * 0.56, 40), _seed(props["key"]), 1.4 * u)
            _stroke(card, pts, ease_out(up), _c(ctx, "text"), _b(ctx, "stroke_px", 4.5) * u)
    return _fullscreen(ctx, beat, t, out, card)


def board_list(ctx, beat, props, t, out, S):
    u, W = ctx.kit.u, ctx.W
    card = _board(ctx)
    tcue = props.get("cue", beat["start"] + 0.1)
    _, th = _write(ctx, card, props["title"], 64 * u, 96 * u, 70 * u, t, tcue, weight=BOLD)
    ul = clamp((t - (tcue + _line_dur(ctx, props["title"]))) / 0.3)
    if ul > 0:
        tw = text_width(props["title"].replace("**", ""), int(round(64 * u)), BOLD, BOLD)
        pts = _wobble(_line_pts(90 * u, 70 * u + th + 6 * u, 102 * u + tw, 70 * u + th + 2 * u, 40), _seed(props["title"]), 1.2 * u)
        _stroke(card, pts, ease_out(ul), _c(ctx, "accent"), _b(ctx, "stroke_px", 4.5) * u)
    numbered = props.get("numbered", True)
    y = 200 * u
    for i, row in enumerate(props["rows"]):
        x = 120 * u
        if numbered:
            _number(ctx, card, x + 22 * u, y + 30 * u, 22 * u, str(i + 1), t, row["cue"] - 0.2, 1.0)
        else:
            _stroke(card, _wobble(_line_pts(x + 6 * u, y + 32 * u, x + 34 * u, y + 30 * u, 12), _seed(i), 0.8 * u), clamp((t - (row["cue"] - 0.2)) / 0.15), _c(ctx, "accent"), 5 * u)
        _write(ctx, card, row["text"], 46 * u, x + 70 * u, y + 6 * u, t, row["cue"], weight=REG)
        y += 92 * u
    return _fullscreen(ctx, beat, t, out, card)


# ---------- OVERLAY_CARD / SELECTIVE_TEXT (stay inside the layout box) ----------
def _box(beat):
    L = beat["layout"]
    return L["x"], L["y"], L["width"], L["height"]


def marker_words(ctx, beat, props, t, out, S):
    u = ctx.kit.u
    k = _env(ctx, beat, t)
    if k <= 0:
        return out
    x, y, w, h = _box(beat)
    drawn = out.copy()
    pad = 18 * u
    size = props.get("size", 54) * u
    lines = []
    for row in props["rows"]:
        for j, ln in enumerate(wrap(row["text"], int(round(size)), REG, w - 2 * pad, BOLD)):
            lines.append((ln, row["cue"], j))
    lh = size * 1.12
    total = lh * len(lines)
    if props.get("panel", True):
        _panel(ctx, drawn, x, y, w, h, _seed(beat.get("id")), k)
    yy = y + max(pad, (h - total) / 2)
    start_prev = None
    for ln, cue, j in lines:
        start = cue if j == 0 else start_prev
        _write(ctx, drawn, ln, size, x + pad, yy, t, start, alpha=k)
        start_prev = start + _line_dur(ctx, ln)
        yy += lh
    return _clip_to(out, drawn, (x, y, w, h))


def circle_word(ctx, beat, props, t, out, S):
    u = ctx.kit.u
    k = _env(ctx, beat, t)
    if k <= 0:
        return out
    x, y, w, h = _box(beat)
    drawn = out.copy()
    if props.get("panel", True):
        _panel(ctx, drawn, x, y, w, h, _seed(beat.get("id")), k)
    cx, cy = x + w / 2, y + h / 2
    cue = props["cue"]
    if props.get("lead"):
        _write(ctx, drawn, props["lead"], 36 * u, cx, y + 12 * u, t, cue - 0.35, color=_c(ctx, "muted"), anchor="ct", alpha=k, underline=False)
        cy += 26 * u
    size = 78 * u
    ww, wh = _write(ctx, drawn, props["word"], size, cx, cy, t, cue, anchor="cm", alpha=k, underline=False, weight=BOLD)
    cp = clamp((t - (cue + _line_dur(ctx, props["word"]))) / 0.4)
    if cp > 0:
        rx = min(ww * 0.62 + 18 * u, w / 2 - 8 * u)
        ry = min(wh * 0.58 + 8 * u, y + h - cy - 10 * u)
        _stroke(drawn, _ellipse_pts(cx, cy, rx, ry, _seed(props["word"])), ease_out(cp), _c(ctx, "accent"), _b(ctx, "stroke_px", 4.5) * u * 1.1, k)
    return _clip_to(out, drawn, (x, y, w, h))


def arrow_note(ctx, beat, props, t, out, S):
    u = ctx.kit.u
    k = _env(ctx, beat, t)
    if k <= 0:
        return out
    x, y, w, h = _box(beat)
    drawn = out.copy()
    if props.get("panel", False):
        _panel(ctx, drawn, x, y, w, h, _seed(beat.get("id")), k)
    direction = props.get("direction", "left")
    cue = props["cue"]
    size = 40 * u
    m = 14 * u
    tw, th = text_width(props["text"].replace("**", ""), int(round(size)), REG, BOLD), size * 1.25
    if direction == "left":
        tx, ty, anchor = x + w - m, y + h / 2 - th / 2, "rt"
        a0, a1 = (x + w - m - tw - 10 * u, y + h / 2), (x + m, y + h / 2 + 12 * u)
    elif direction == "right":
        tx, ty, anchor = x + m, y + h / 2 - th / 2, "lt"
        a0, a1 = (x + m + tw + 10 * u, y + h / 2), (x + w - m, y + h / 2 + 12 * u)
    elif direction == "up":
        tx, ty, anchor = x + w / 2, y + h - m - th, "ct"
        a0, a1 = (x + w / 2, y + h - m - th - 8 * u), (x + w / 2 + 16 * u, y + m)
    else:  # down
        tx, ty, anchor = x + w / 2, y + m, "ct"
        a0, a1 = (x + w / 2, y + m + th + 8 * u), (x + w / 2 + 16 * u, y + h - m)
    _write(ctx, drawn, props["text"], size, tx, ty, t, cue, anchor=anchor, alpha=k)
    ap = clamp((t - (cue + _line_dur(ctx, props["text"]))) / 0.35)
    if ap > 0:
        _arrow(drawn, a0[0], a0[1], a1[0], a1[1], ease_out(ap), _c(ctx, "accent"), _b(ctx, "stroke_px", 4.5) * u, _seed(props["text"]), alpha=k)
    return _clip_to(out, drawn, (x, y, w, h))


# ---------- PRESENTER_INSET ----------
def board_inset(ctx, beat, props, t, out, S):
    """Presenter shrinks into a hand-framed window; the rest becomes the board with a title and points."""
    u, fps, W, H = ctx.kit.u, ctx.fps, ctx.W, ctx.H
    mv = ctx.tokens["motion"]
    a, e = beat["start"], beat["end"]
    move_in, move_out = mv["inset_move_in_frames"] / fps, mv["inset_move_out_frames"] / fps
    p = min(smoother((t - a) / move_in), smoother((e - t) / move_out))
    if p <= 0:
        return S.copy()
    pl = beat["presenter_layout"]
    res = out * (1 - p) + _board(ctx) * p
    dx, dy, dw, dh = [v0 + (v1 - v0) * p for v0, v1 in zip((0, 0, W, H), (pl["x"], pl["y"], pl["width"], pl["height"]))]
    iw, ih = max(int(round(dw)), 2), max(int(round(dh)), 2)
    src_cx = props.get("source_cx", W / 2)
    sw = min(W, H * dw / dh)
    sx0 = clamp(src_cx - sw / 2, 0, W - sw) * p
    s = dw / sw if p > 0.001 else 1.0
    sh = dh / s
    sy0 = max(0.0, (H - sh) / 2) * p
    M = np.float32([[s, 0, -sx0 * s], [0, s, -sy0 * s]])
    patch = cv2.warpAffine(S, M, (iw, ih), flags=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    X, Y = int(round(dx)), int(round(dy))
    x0, y0, x1, y1 = max(X, 0), max(Y, 0), min(X + iw, W), min(Y + ih, H)
    if x1 > x0 and y1 > y0:
        res[y0:y1, x0:x1] = patch[y0 - Y:y1 - Y, x0 - X:x1 - X]
    if p > 0.6:
        fk = (p - 0.6) / 0.4
        for side in _rect_pts(X, Y, iw, ih, _seed(beat.get("id"), "frame"), 1.0 * u):
            _stroke(res, side, 1.0, _c(ctx, "text"), 4 * u, fk)
    landed = a + move_in
    if t < landed:
        return res
    on_left = pl["x"] + pl["width"] / 2 < W / 2
    cx0 = (pl["x"] + pl["width"] + 56 * u) if on_left else 64 * u
    cx1 = (W - 56 * u) if on_left else (pl["x"] - 48 * u)
    tcue = max(props.get("cue", landed + 0.05), landed + 0.05)
    _, th = _write(ctx, res, props["title"], 58 * u, cx0, 64 * u, t, tcue, weight=BOLD)
    y = 64 * u + th + 44 * u
    for i, row in enumerate(props.get("rows", [])):
        rc = max(row["cue"], landed + 0.2)
        _number(ctx, res, cx0 + 20 * u, y + 26 * u, 19 * u, str(i + 1), t, rc - 0.2, 1.0)
        for j, ln in enumerate(wrap(row["text"], int(round(40 * u)), REG, cx1 - cx0 - 60 * u, BOLD)):
            _write(ctx, res, ln, 40 * u, cx0 + 58 * u, y + 4 * u + j * 46 * u, t, rc + j * 0.4)
            y += 46 * u
        y += 34 * u
    return res


COMPONENTS = {
    "board-title": board_title,
    "board-list": board_list,
    "marker-words": marker_words,
    "circle-word": circle_word,
    "arrow-note": arrow_note,
    "board-inset": board_inset,
}
