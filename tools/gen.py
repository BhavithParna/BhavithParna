#!/usr/bin/env python3
"""Pixel burst: three ray-marched pixel-art subjects that detonate and rebuild each other.

  python gen.py            -> profile.svg   (sprites are cached in c_*.npy; delete to re-render)

Pipeline
  1. sprites.py renders each subject as dithered pixel art, NF poses per subject.
  2. The first pose of each subject is split into cells; every cell is one particle.
  3. A 3D particle simulation carries every particle from its cell in one subject to its cell in
     the next:  brain -(overload)-> spiral galaxy -> drone -(comet strike)-> bouncing rubble pile
     -> astronaut -(ground eruption)-> double helix -> brain.
  4. Each trajectory is reduced to a few linear key-frames (optimal break points per bin, by
     dynamic programming) and written as one <rect> + <animateMotion>.
  5. Flash / shock ring / spark streaks / comet and the live holds are run-length sprite frames.
  Everything is SMIL on one shared clock: no script, no CSS animation, no external resources.
"""
import os, sys
import numpy as np
import sprites as S
from sprites import W, H, PAL, OFF, RAMPS, BAYER, NF

U = 4                                   # svg units per cell  (viewBox 640 x 320)
T = 6.3                                 # seconds per subject
LOOP = 3 * T
STEP = .118                             # sprite frame time during the holds
NSTEP = 2 * NF - 1                      # poses are played there and back again
HOLD = NSTEP * STEP                     # 2.0 s of life before the charge
TD = 2.40                               # detonation, seconds into a subject's slot
REST = 6.05                             # everything has snapped home by here
NAMES = ['brain', 'drone', 'fig']
IMPACT = np.array([[84, 33], [40, 47], [78, 77]], float)   # in cells
CZ, JIT = 7, 10                          # distance zones, timing jitter steps per zone
K = (8, 7, 8)                           # flight key-frames per transition
rng = np.random.default_rng(5)


def load():
    out = []
    for n in NAMES:
        f = f'c_{n}.npy'
        if not os.path.exists(f): np.save(f, S.frames(n))
        out.append(np.load(f))
    if not os.path.exists('c_spark.npy'):
        sp = []
        for s in range(NSTEP):
            i = min(s, 2 * NF - 2 - s); e = (1 - np.cos(np.pi * i / (NF - 1))) / 2
            sp.append(S.brain_frame(-30 + 34 * e, .05 + s * .155))
        np.save('c_spark.npy', np.array(sp))
    return out, np.load('c_spark.npy')


# ---------------------------------------------------------------- run-length frames
def rle(mask):
    d = ''; px = py = 0
    for y in np.flatnonzero(mask.any(1)):
        r = np.flatnonzero(np.diff(np.r_[0, mask[y].astype(np.int8), 0]))
        for a, b in zip(r[::2], r[1::2]):
            A = f'M{a} {y}'; dx, dy = a - px, y - py
            B = f'm{dx}' + (f' {dy}' if dy >= 0 else f'{dy}')
            d += (A if len(A) <= len(B) or not d else B) + f'h{b - a}'; px, py = b, y
    return d

def short(c):
    return '#' + c[1::2] if c[1] == c[2] and c[3] == c[4] and c[5] == c[6] else c

def paint(fr, pal=PAL):
    return ''.join(f'<path stroke="{short(pal[c])}" d="{rle(fr == c)}"/>' for c in np.unique(fr[fr < 255]))

def tf(t):
    s = f'{t / LOOP:.4f}'.rstrip('0').rstrip('.')
    return s[1:] if s.startswith('0.') else s

def show(windows):
    """discrete visibility for a list of (t0, t1) windows, wrapping round the loop"""
    ev = []
    for a, b in windows:
        a, b = a % LOOP, b % LOOP
        ev += [(a, b)] if a < b else ([(a, LOOP), (0, b)] if b > 0 else [(a, LOOP)])
    ev.sort(); m = []
    for a, b in ev:
        if m and a <= m[-1][1] + 1e-6: m[-1][1] = max(b, m[-1][1])
        else: m.append([a, b])
    kt, v = [], []
    if m[0][0] > 0: kt.append(0); v.append('hidden')
    for a, b in m:
        kt.append(a); v.append('visible')
        if b < LOOP - 1e-6: kt.append(b); v.append('hidden')
    v = ['none' if x == 'hidden' else 'inline' for x in v]
    return (v[0], f'<animate attributeName="display" dur="{LOOP:g}s" repeatCount="indefinite" calcMode="discrete" '
            f'keyTimes="{";".join(tf(x) for x in kt)}" values="{";".join(v)}"/>')

def gshow(windows, body, extra=''):
    v, a = show(windows)
    return f'<g{" display=" + chr(34) + "none" + chr(34) if v == "none" else ""}{extra}>{a}{body}</g>'


# ---------------------------------------------------------------- particles
def cells(fr, n, imp):
    y, x = np.nonzero(fr < 255); c = fr[y, x]
    if len(y) > n: raise SystemExit(f'{len(y)} cells > {n} particles')
    ex = rng.choice(len(y), n - len(y), replace=False)       # spare particles hide behind a twin
    y, x, c = np.r_[y, y[ex]], np.r_[x, x[ex]], np.r_[c, c[ex]]
    d = np.hypot(x + .5 - imp[0], (y + .5 - imp[1]) * (1.0 if imp[1] < 70 else 1.35)) + rng.normal(0, 1.2, n)
    o = np.argsort(d)
    return np.stack([x, y], 1)[o], c[o]

def lumin(c):
    h = PAL[c]; return np.array([.3 * int(a[1:3], 16) + .59 * int(a[3:5], 16) + .11 * int(a[5:], 16) for a in h])

def curl(p, t, k=.011):
    x, y = p[:, 0] * k, p[:, 1] * k
    u = np.cos(y * 1.7 + t * .9 + 1.1) + .6 * np.cos(y * 3.1 - x * 1.3 + 2.)
    v = np.cos(x * 1.4 - t * .8 + .4) + .6 * np.cos(x * 2.9 + y * 1.1 + 4.)
    return np.stack([u, v], 1)

DT = 1 / 120
C0 = np.array([320., 160.])

def sectors(p, rnd, ns=36):
    """order points by (angle quantile, radius) so two clouds can be paired with short paths"""
    q = p - C0; a = np.arctan2(q[:, 1] * 1.8, q[:, 0]); n = len(p)
    sec = np.empty(n, int); sec[np.argsort(a)] = np.arange(n) * ns // n
    return np.lexsort((np.hypot(q[:, 0], q[:, 1] * 1.8) + rnd, sec))

def galaxy(n, style):
    """two-armed tilted spiral; returns f(t) -> positions"""
    core = style == 2
    rho = np.where(core, np.abs(rng.normal(0, .115, n)), .10 + .95 * rng.random(n) ** .72)
    arm = rng.integers(0, 2, n) * np.pi
    lag = np.where(style == 1, .42, 0.)                               # teal fringe trails the ember arms
    th0 = arm + 2.35 * np.log(np.maximum(rho, .05) / .1) - lag + rng.normal(0, .17, n) * (1 + .25 / (rho + .15))
    th0 = np.where(core, rng.uniform(0, 2 * np.pi, n), th0)
    jx, jy = rng.normal(0, 5, n), rng.normal(0, 4, n)
    def f(t):
        th = th0 + 1.05 * t / (.42 + rho)
        x, y = rho * 304 * np.cos(th) + jx, rho * 142 * np.sin(th) + jy
        c, s_ = np.cos(-.16), np.sin(-.16)
        return np.stack([C0[0] + c * x - s_ * y, C0[1] - 4 + s_ * x + c * y], 1)
    return f

def helix(n, style):
    """double helix across the whole frame; ember and teal strands, cream rungs"""
    turns = 2.6; x = rng.uniform(-14, 654, n); nr = 21
    rung = style == 2
    xr = (np.floor(rng.random(n) * nr) + .5) / nr * 668 - 14
    x = np.where(rung, xr + rng.normal(0, .8, n), x); sgn = np.where(style == 0, 1., -1.)
    u = sgn.copy()
    for r_ in np.unique(xr[rung]):                                    # evenly spaced beads on every rung
        m = np.flatnonzero(rung & (xr == r_)); u[m] = np.linspace(-.94, .94, len(m))
    off = rng.normal(0, 1, (n, 2)) * np.where(rung, .3, 4.3)[:, None]
    def f(t):
        ph = (np.where(rung, xr, x) / 640) * turns * 2 * np.pi - 2.7 * t
        fat = np.where(rung, 1, 1 + .45 * np.sin(ph) * u)             # near side reads thicker
        y = C0[1] + 94 * np.cos(ph) * u + off[:, 1] * fat
        return np.stack([x + off[:, 0] * fat, y - (x - 320) * .06], 1)
    return f

def flight(k, P0, P1, delay, tarr, style, hero):
    """Simulate transition k. Returns times (s after TD) and projected path [nt, n, 3] = x, y, scale."""
    n = len(P0); F = 700.; imp = IMPACT[k] * U
    r = P0 + U / 2 - imp; a = np.arctan2(r[:, 1], r[:, 0]) + rng.normal(0, .22, n); hot = rng.random(n)
    # most debris bunches into jets, so the blast reads as rays rather than confetti
    nj = (22, 22, 17)[k]; jets = np.sort(rng.uniform(-np.pi, np.pi, nj)); jl = rng.uniform(.62, 1.35, nj)
    def jet(a, pull=.92, frac=.84):
        d = np.angle(np.exp(1j * (jets[None] - a[:, None]))); m = np.abs(d).argmin(1); on = rng.random(n) < frac
        return a + np.where(on, pull * d[np.arange(n), m], 0), np.where(on, jl[m], 1.), on
    if k < 2: a, jr, on = jet(a)
    if k == 0:     # neural overload: a spherical shell bursts from the core
        el = np.arcsin(rng.uniform(-1, 1, n)); reach = 80 + 250 * rng.random(n) ** .8 + 40 * rng.exponential(.5, n); kk = 3.6; g = 20.
        V = np.stack([np.cos(a) * np.cos(el) * 1.45, np.sin(a) * np.cos(el) * .80, -np.sin(el) * .7], 1) * (reach * jr * kk)[:, None]
    elif k == 1:   # struck from the left: debris shears to the right, falls and bounces
        el = rng.normal(0, .6, n); reach = 50 + 230 * rng.random(n) ** .8; kk = 1.6; g = 980.
        V = np.stack([np.cos(a) * np.cos(el), np.sin(a) * np.cos(el) * .8, -np.sin(el) * .6], 1) * (reach * jr * kk)[:, None]
        V[:, 0] += -110 + 390 * rng.random(n) ** 1.2; V[:, 1] -= 150 + 330 * rng.random(n)
    else:          # eruption from below: a fountain
        el = rng.normal(0, .5, n); reach = 120 + 290 * rng.random(n); kk = 2.5; g = 300.
        b = -np.pi / 2 + rng.normal(0, .66, n); b, jr, on = jet(b)
        V = np.stack([np.cos(b) * 1.45, np.sin(b) * 1.0, -np.sin(el) * .5], 1) * (reach * jr * kk)[:, None]
    if k != 1: V[on, :2] -= (.95 if k == 0 else .80) * r[on] * kk                          # jets leave from the core, not from each cell
    V *= np.exp(rng.normal(0, .10, n))[:, None]
    V[hero, 2] = -kk * rng.uniform(430, 720, hero.sum()); V[hero, :2] *= .42      # chunks thrown at the lens
    p = np.c_[P0 + U / 2., np.zeros(n)]; v = np.zeros((n, 3)); go = np.zeros(n, bool)
    nt = int((REST - TD) / DT) + 2; tt = np.arange(nt) * DT
    T1 = np.c_[P1 + U / 2., np.zeros(n)]
    dur = np.array([1.25, 1.00, 1.30])[k] + rng.normal(0, .07, n); ts = tarr - dur
    spin = np.array([.95, -.45, 1.25])[k] * (1 + rng.normal(0, .10, n))
    heap = np.zeros(W, int); done = np.zeros(n, bool)                  # settled debris, one count per column
    form = {0: galaxy, 2: helix}.get(k)
    tg0, tg1 = {0: (.42, 1.12), 2: (.42, 1.10)}.get(k, (0, 0)); gj = rng.uniform(-.10, .10, n)
    free = np.zeros((nt, n, 3))
    for s in range(nt):
        t = tt[s]
        new = (t >= delay) & ~go; v[new] = V[new]; go |= new
        v[go] *= np.exp(-kk * DT); v[go & ~done, 1] += g * DT; p[go] += v[go] * DT
        m = go & ~done; p[m, :2] += curl(p[m], t) * (26 * np.clip(t - delay[m] - .3, 0, 1))[:, None] * DT
        if k == 1:
            wall = ((p[:, 0] < 3) & (v[:, 0] < 0)) | ((p[:, 0] > 637) & (v[:, 0] > 0)); v[wall, 0] *= -.55
            col = np.clip(p[:, 0] // U, 0, W - 1).astype(int); fl = H * U - 2. - U * heap[col]
            hit = np.flatnonzero((p[:, 1] >= fl) & (v[:, 1] > 0) & go & ~done)
            for i in hit:
                if v[i, 1] < 150 or t > 1.75:                          # settle: roll to the lowest neighbouring column
                    c_ = col[i]; nb_ = np.arange(max(c_ - 4, 0), min(c_ + 5, W)); b = nb_[np.argmin(heap[nb_] + .15 * np.abs(nb_ - c_))]
                    p[i] = (b * U + 2, H * U - 2. - U * heap[b], 0); heap[b] += 1; done[i] = True; v[i] = 0
                else:
                    v[i, 1] *= -(.22 + .26 * hot[i]); v[i, 0] *= .62; v[i, 2] = 0; p[i, 1] = fl[i]
            v[done] = 0
        free[s] = p
    if form:
        f = form(n, style); ia = int((tg0 + .22) / DT); G0 = f(tt[ia]); perm = np.empty(n, int)
        for st in range(3):                                            # pair inside a style: short, uncrossed paths
            m = np.flatnonzero(style == st)
            perm[m[sectors(free[ia][m, :2], 0)]] = m[sectors(G0[m], 0)]
    out = np.zeros((nt, n, 3))
    for s in range(nt):
        t = tt[s]; q0 = free[s]
        if form:
            u = np.clip((t - tg0 - gj) / (tg1 - tg0), 0, 1); gw = (u * u * u * (u * (6 * u - 15) + 10))[:, None]
            G = np.c_[f(t)[perm], np.zeros(n)]
            q0 = q0 * (1 - gw) + G * gw
        w = np.clip((t - ts) / dur, 0, 1)
        e = w ** 3.2; ph = spin * w ** 1.7; c_, s_ = np.cos(ph), np.sin(ph); q = q0 - T1
        qx = c_ * q[:, 0] - s_ * q[:, 1]; qy = s_ * q[:, 0] + c_ * q[:, 1]
        if k == 1: qy = qy - 80 * np.sin(np.pi * w ** 2.4) * (.35 + hot)      # leap up off the floor
        out[s] = T1 + np.stack([qx, qy, q[:, 2] * (1 - w)], 1) * (1 - e)[:, None]
    # spring overshoot after arrival, along the direction of travel
    ia = np.clip((tarr / DT).astype(int), 6, nt - 1); idx = np.arange(n)
    dirv = out[ia - 2, idx, :2] - out[ia - 6, idx, :2]; sp = np.hypot(*dirv.T) + 1e-6
    amp = np.clip(sp * .55, 3, 14)[:, None] * dirv / sp[:, None]
    dt_ = np.clip(tt[:, None] - tarr[None], 0, None)
    out[:, :, :2] += (np.sin(dt_ * 2 * np.pi / .26) * np.exp(-dt_ / .075) * 1.75)[..., None] * amp[None]
    sc = F / (F + np.clip(out[..., 2], -F * .82, 900))
    out[..., :2] = C0 + (out[..., :2] - C0) * sc[..., None]; out[..., 2] = sc
    return tt, out

def breaks(P, k):
    """P [nt, m, 2]: choose k interior break points minimising the piecewise-linear error."""
    nt = len(P); cost = np.full((nt, nt), np.inf); idx = np.arange(nt)
    for i in range(nt):
        for j in range(i + 1, nt):
            if j == i + 1: cost[i, j] = 0; continue
            w = ((idx[i + 1:j] - i) / (j - i))[:, None, None]
            e = P[i + 1:j] - (P[i] * (1 - w) + P[j] * w)
            cost[i, j] = np.minimum((e ** 2).sum(-1), 3000).mean(1).sum()
    best = cost[0].copy(); back = []
    for _ in range(k):
        m = best[:, None] + cost; b = m.argmin(0); back.append(b); best = m[b, idx]
    out = []; j = nt - 1
    for b in back[::-1]: j = b[j]; out.append(j)
    return out[::-1], best[nt - 1]


# ---------------------------------------------------------------- blast effects (cell frames)
FXP = ['#ffffff', '#fff3d6', '#ffd59a', '#ff9a4d', '#e8763f', '#c1502e', '#7a2a20', '#b4fbe8', '#5fd0ba', '#3c7268', '#1f4643']
FXN, FXDT, R0 = 15, .045, 150
def fx_frames():
    r2 = np.random.default_rng(3); out = []
    yy, xx = np.mgrid[-88:88, -R0:R0]; rr = np.hypot(xx + .5, yy + .5); an = np.arctan2(yy + .5, xx + .5)
    B = BAYER[yy % 4, xx % 4]
    n = 64; ang = (np.arange(n) + r2.uniform(.12, .88, n)) * 2 * np.pi / n
    ang += .09 * (np.abs(np.sin(2 * ang)) < .1)                          # no streak exactly on an axis
    sp = 60 + 130 * r2.random(n) ** 1.2; ln_ = r2.uniform(.6, 1.5, n)
    spikes = 1 + sum(h_ * np.exp(-(np.angle(np.exp(1j * (an - a_))) / w_) ** 2) for a_, h_, w_ in zip(np.arange(11) * 2 * np.pi / 11 + r2.normal(0, .16, 11), r2.uniform(.35, 1.0, 11), r2.uniform(.05, .11, 11)))
    for i in range(FXN):
        t = (i + .6) * FXDT; f = np.full(rr.shape, 255, np.uint8)
        # shock ring
        rad = 172 * (1 - np.exp(-t / .30)); wd = 1.2 + 8.5 * np.exp(-t / .16); den = np.clip(1.15 * np.exp(-t / .30), 0, 1)
        q = (rr - rad) / wd
        ring = (np.abs(q) < 1) & ((1 - np.abs(q)) * den * 1.5 > B)
        if i: f[ring] = np.where(q > .35, 8, np.where(q > -.2, 7 if t < .25 else 8, 9))[ring]
        q2 = (rr - rad * .72) / (wd * 1.7)
        ring2 = (np.abs(q2) < 1) & ((1 - np.abs(q2)) * den * .75 > B)
        if i: f[ring2] = np.where(q2 > 0, 5, 6)[ring2]
        # spark streaks
        for a_, s_, l_ in zip(ang, sp, ln_):
            h1 = s_ * (1 - np.exp(-t * 4.2)); h0 = s_ * (1 - np.exp(-max(0, t - .085 * l_) * 4.2)); life = t / (.36 * l_ + .14)
            if life > 1: continue
            for h in np.arange(max(h0, 3), h1, .5):
                x, y = int(np.floor(np.cos(a_) * h)) + R0, int(np.floor(np.sin(a_) * h + 22 * t * t)) + 88
                if 0 <= x < 2 * R0 and 0 <= y < 176:
                    u = (h - h0) / (h1 - h0 + 1e-6)
                    f[y, x] = (1 if u > .8 else 3 if u > .45 else 4) if life < .45 else (3 if u > .7 else 4 if u > .3 else 6)
        # flash
        if i < 6:
            R_ = [17, 27, 32, 34, 33, 30][i] * spikes; de = [1.5, 1.35, .95, .62, .36, .16][i]
            z = rr / R_; fl = (z < 1) & ((1 - z ** 1.6) * de * 1.35 > B * .95)
            hue = z + i * .24 + (B - .5) * .22
            col = np.select([hue < .52, hue < .74, hue < .95, hue < 1.3, hue < 1.65], [0, 1, 2, 3, 4], 5)
            f[fl] = col[fl]
        out.append(f)
    return out

def comet_frames(p0, p1, n=8):
    out = []; r2 = np.random.default_rng(9); yy, xx = np.mgrid[0:H, 0:W]; B = BAYER[yy % 4, xx % 4]
    p0, p1 = np.array(p0, float), np.array(p1, float); d = p1 - p0; L = np.hypot(*d); d /= L; nrm = np.array([-d[1], d[0]])
    for i in range(n):
        h = p0 + d * L * (i + 1) / n; f = np.full((H, W), 255, np.uint8)
        q = np.stack([xx + .5 - h[0], yy + .5 - h[1]], -1); al = -(q @ d); s = np.abs(q @ nrm + .6 * np.sin(al * .5 + i * 2))
        tail = 46; w = 3.0 * (1 - np.clip(al, 0, tail) / tail) ** .8
        m = (al > 0) & (al < tail) & (s < w) & ((1 - al / tail) * 1.5 > B)
        f[m] = np.select([al < 5, al < 13, al < 24, al < 34], [1, 2, 3, 4], 5)[m]
        f[(np.abs(q) < 2.2).all(-1)] = 0
        out.append(f)
    return out

def glint(base, step, n=6):
    """a diagonal band of light that sweeps over a freshly locked sprite"""
    yy, xx = np.mgrid[0:H, 0:W]; pos = -34 + (step + .5) * (W + 68) / n
    m = np.abs(xx + .9 * (yy - 40) - pos) < 5.5; out = np.full(base.shape, 255, np.uint8)
    for r in RAMPS:
        o, n_ = OFF[r], len(RAMPS[r])
        if r in ('ink', 'led', 'spark'): continue
        s = m & (base >= o) & (base < o + n_ - 1); out[s] = np.minimum(base[s] + 2, o + n_ - 1)
    return out


# ---------------------------------------------------------------- build
def hexmix(a, b, f):
    A = [int(a[i:i + 2], 16) for i in (1, 3, 5)]; B = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return '#%02x%02x%02x' % tuple(round(x + (y - x) * f) for x, y in zip(A, B))

def lift(c):
    """keep dark cells legible against the night while they fly"""
    return c if lumin(np.array([np.flatnonzero(PAL == c)[0]]))[0] > 62 else hexmix(c, '#6f9ab5', .45)

def build():
    spr, spark = load()
    N = max((f[0] < 255).sum() for f in spr)
    print('particles', N, [(f[0] < 255).sum() for f in spr])
    P, Cc = zip(*[cells(spr[k][0], N, IMPACT[k]) for k in range(3)])
    P, Cc = [p.copy() for p in P], [c.copy() for c in Cc]
    # colour zones: inside each, pair similar colours so swarms share fill groups
    zone = np.arange(N) * CZ // N
    for z in range(CZ):
        i = np.flatnonzero(zone == z)
        for k in range(3):
            o = np.lexsort((rng.random(len(i)), Cc[k][i], np.round(lumin(Cc[k][i]))))
            P[k][i], Cc[k][i] = P[k][i][o], Cc[k][i][o]
    # motion bins share key times: zone (distance from the blast) x timing jitter
    jit = rng.integers(0, JIT, N); bins = zone * JIT + jit; nb = CZ * JIT
    jd = np.linspace(0, 1, JIT)
    zf = zone / (CZ - 1)
    # colour groups; each gets a role: 0 ember, 1 teal, 2 cream-hot
    trip = {}
    for i in range(N): trip.setdefault((zone[i], Cc[0][i], Cc[1][i], Cc[2][i]), []).append(i)
    style = np.zeros(N, int); quota = np.array([.46, .33, .21]); have = np.zeros(3)
    order_ = list(trip); rng.shuffle(order_)
    for g in sorted(map(tuple, order_), key=lambda g: -len(trip[g])):
        a = int(np.argmin(have / quota)); have[a] += len(trip[g]); style[trip[g]] = a
    hero = rng.random(N) < .085
    paths, tms = [], []
    for k in range(3):
        nx = (k + 1) % 3
        delay = np.array([.11, .20, .22])[k] * zf + .035 * jd[jit]
        lo, sp_, jv = [(2.30, .62, .36), (2.36, .62, .34), (2.42, .46, .40)][k]
        tarr = lo + sp_ * zf + jv * jd[jit]
        tms.append((delay, tarr)); paths.append(flight(k, P[k] * U, P[nx] * U, delay, tarr, style, hero)[1])
    big = hero
    print('foreground chunks', big.sum())
    keys = {}; err = 0
    sub = 4
    for b in range(nb):
        i = np.flatnonzero(bins == b); ks = []
        for k in range(3):
            dl, ta = tms[k]; a = int(dl[i[0]] / DT); e = int(min(ta[i[0]] + .28, REST - TD) / DT)
            ix = np.unique(np.r_[np.arange(a, min(a + 24, e), 2), np.arange(a + 24, e, sub), e])
            br, c = breaks(paths[k][ix][:, i, :2], K[k]); err += c
            ks.append((a, ix[br], e))
        keys[b] = ks
    print('mean dp error', err / nb / 3)
    # ---- particles markup, grouped by colour triple
    trip = {}
    for i in range(N): trip.setdefault((big[i], zone[i], Cc[0][i], Cc[1][i], Cc[2][i]), []).append(i)
    print('colour groups', len(trip))
    out = []
    dur = f'dur="{LOOP:g}s" repeatCount="indefinite"'
    kts = {}
    for b, ks in keys.items():
        kt = ['0']
        for k, (a, br, e) in enumerate(ks):
            kt += [tf3((k * T + TD + s * DT)) for s in [a, *br, e]]
        kts[b] = ';'.join(kt + ['1'])
    for (bg, z, c0, c1, c2), ii in sorted(trip.items(), key=lambda x: (x[0][0], x[1][0])):
        cs = [PAL[c0], PAL[c1], PAL[c2]]
        h = (int(c0) * 7 + int(c1) * 13 + int(c2) * 29 + int(z) * 5) % 100 / 100; sty = style[ii[0]]
        kt, v = [0], [cs[0]]
        for k in range(3):
            a, b = cs[k], cs[(k + 1) % 3]; t0 = k * T + TD; zf_ = z / (CZ - 1)
            pre = t0 - .38 + .30 * zf_; bo = t0 + [.11, .20, .22][k] * zf_
            warm = k == 0 or (k == 2 and z < 3)                       # the drone gets no warning, it is hit
            ta = t0 + np.mean(tms[k][1][ii])                          # lock-in time of this group
            st = [(pre, hexmix(a, '#ff8a3d', .40)) if warm else None, (pre + .15, hexmix(a, '#ffb060', .62)) if warm and pre + .19 < bo else None, (bo - .03, '#fffaf0'), (bo + .11, '#ffe2ae')]
            if k == 1:      # debris keeps its own colour after the flash, embers glow on the floor
                if sty == 0: st += [(bo + .26, '#ff9a4d'), (bo + .7 + .3 * h, '#e8763f'), (bo + 1.3 + .4 * h, '#c1502e')]
                else: st += [(bo + .24, hexmix(a, '#ffd59a', .4)), (bo + .5 + .3 * h, lift(a))]
            elif sty == 0:  st += [(bo + .24, '#ff9a4d'), (bo + .55 + .3 * h, ['#e8763f', '#f08a4e'][h > .5]), (bo + 1.15 + .3 * h, ['#e8763f', '#d9622f'][h > .6])]
            elif sty == 1:  st += [(bo + .24, '#ff9a4d'), (bo + .52 + .3 * h, ['#5fd0ba', '#4fae9b'][h > .5]), (bo + 1.2 + .3 * h, ['#5fae9c', '#3f8577'][h > .5])]
            else:           st += [(bo + .26, '#ffd59a'), (bo + .7, '#ffe9c4'), (bo + 1.3, ['#fff3d6', '#ffd9a6'][h > .6])]
            prev = st[-1][1]
            st += [(ta - .42, hexmix(prev, b, .5)), (ta - .16, b)]
            for x in st:
                if x: kt.append(x[0]); v.append(x[1])
            assert all(np.diff(kt) > 0), kt
        body = []
        for i in ii:
            b = bins[i]; o = U / 2 if not bg else 0
            pt = lambda q: f'{round(q[0] - o)} {round(q[1] - o)}'
            home = [f'{P[k][i][0] * U + U // 2 - int(o)} {P[k][i][1] * U + U // 2 - int(o)}' for k in range(3)]
            vals = [home[0]]; sc = ['1']
            for k, (a, br, e) in enumerate(keys[b]):
                vals += [home[k]] + [pt(paths[k][s, i]) for s in br] + [home[(k + 1) % 3]]
                sc += ['1'] + [f'{max(paths[k][s, i, 2], .8):.1f}'.rstrip('0').rstrip('.') for s in br] + ['1']
            vals.append(home[0]); sc.append('1')
            m = f'<animateMotion {dur} calcMode="linear" keyTimes="{kts[b]}" values="{";".join(vals)}"/>'
            if bg: body.append(f'<rect x="-2" y="-2" width="4" height="4">{m}<animateTransform attributeName="transform" type="scale" {dur} keyTimes="{kts[b]}" values="{";".join(sc)}"/></rect>')
            else: body.append(f'<rect width="4" height="4">{m}</rect>')
        out.append(f'<g fill="{short(cs[0])}"><animate attributeName="fill" {dur} calcMode="discrete" keyTimes="{";".join(tf3(x) for x in kt)}" values="{";".join(short(x) for x in v)}"/>{"".join(body)}</g>')
    parts = ''.join(out)
    # camera shake
    sk_t, sk_v = [0], ['0 0']
    for k in range(3):
        t0 = k * T + TD
        for j in range(8): sk_t.append(t0 - .36 + j * .042); sk_v.append(f'{(-1) ** j * (1 + j // 4)} {[0, 1, -1, 0][j % 4]}')
        for j in range(12):
            a = 11 * .74 ** j; sk_t.append(t0 + j * .036); sk_v.append(f'{a * np.cos(j * 2.4 + k):.0f} {a * np.sin(j * 2.9 + 1 + k):.0f}')
        sk_t.append(t0 + .45); sk_v.append('0 0')
    shake = f'<animateTransform attributeName="transform" type="translate" {dur} calcMode="discrete" keyTimes="{";".join(tf(x) for x in sk_t)}" values="{";".join(sk_v)}"/>'
    particles = gshow([(k * T + HOLD - .03, (k + 1) * T + .04) for k in range(3)], f'<g shape-rendering="crispEdges">{shake}{parts}</g>')

    # ---- live holds
    holds = []
    for k in range(3):
        t0 = k * T
        for i in range(NF):
            w = [(t0 + s * STEP, t0 + (s + 1) * STEP) for s in {i, 2 * NF - 2 - i}]
            if i == 0: w = [(t0 - .10, t0 + STEP), (t0 + HOLD - STEP, t0 + HOLD)]
            holds.append(gshow(w, paint(spr[k][i])))
        for s in range(NSTEP):
            b = spr[k][min(s, 2 * NF - 2 - s)]; ov = np.full(b.shape, 255, np.uint8)
            if s < 6: ov = glint(b, s)
            if k == 0 and s > 0:
                dff = (spark[s] != b) & (spark[s] < 255) & (b < 255); ov[dff] = spark[s][dff]
            if (ov < 255).any(): holds.append(gshow([(t0 + s * STEP, t0 + (s + 1) * STEP)], paint(ov)))
    cell = 'fill="none" shape-rendering="crispEdges" transform="scale(4)translate(0 .5)"'
    holds = f'<g {cell}>{"".join(holds)}</g>'

    # ---- effects
    fx = []
    for i, f in enumerate(fx_frames()):
        fx.append(gshow([(k * T + TD - .01 + i * FXDT, k * T + TD - .01 + (i + 1) * FXDT) for k in range(3)], paint(f, FXP)))
    mv = ';'.join(f'{int(x - R0) * 4} {int(y - 88) * 4 + 2}' for x, y in IMPACT)
    fxg = f'<g><animateTransform attributeName="transform" type="translate" {dur} calcMode="discrete" keyTimes="0;{tf(T)};{tf(2 * T)}" values="{mv}"/><g fill="none" shape-rendering="crispEdges" transform="scale(4)">{"".join(fx)}</g></g>'
    cm = comet_frames((-20, 4), IMPACT[1]); cdt = .036
    com = ''.join(gshow([(T + TD - .01 - (len(cm) - i) * cdt, T + TD - .01 - (len(cm) - i - 1) * cdt)], paint(f, FXP)) for i, f in enumerate(cm))
    com = f'<g {cell}>{com}</g>'
    glow = ''
    for k in range(3):
        t0 = k * T + TD; x, y = IMPACT[k] * 4
        kt = [0, t0 - .4, t0 - .02, t0 + .03, t0 + .35, t0 + 1.5]; v = [0, 0, .35, 1, .55, 0]
        glow += (f'<circle cx="{x:g}" cy="{y:g}" r="330" fill="url(#b)" opacity="0"><animate attributeName="opacity" {dur} '
                 f'keyTimes="{";".join(tf(a) for a in kt)};1" values="{";".join(f"{a:g}" for a in v)};0"/></circle>')

    # ---- quiet backdrop
    r3 = np.random.default_rng(21); st = np.full((H, W), 255, np.uint8)
    for _ in range(150): st[r3.integers(1, H - 1), r3.integers(1, W - 1)] = r3.choice([0, 0, 0, 1, 1, 2])
    stars = f'<g {cell}>{paint(st, ["#14233b", "#1d3350", "#38556f"])}</g>'
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="600" viewBox="0 0 640 320" role="img" aria-label="Pixel-art brain, quadcopter and brick astronaut exploding into one another">'
           '<style>.still{display:none}@media(prefers-reduced-motion:reduce){.live{display:none}.still{display:inline}}</style>'
           '<defs><clipPath id="c"><rect width="640" height="320" rx="7.5"/></clipPath>'
           '<radialGradient id="n" cx=".5" cy=".46" r=".62"><stop stop-color="#0e2238"/><stop offset=".55" stop-color="#091629"/><stop offset="1" stop-color="#060d18"/></radialGradient>'
           '<radialGradient id="b"><stop stop-color="#e8763f" stop-opacity=".55"/><stop offset=".35" stop-color="#c1502e" stop-opacity=".24"/><stop offset="1" stop-color="#c1502e" stop-opacity="0"/></radialGradient>'
           '<pattern id="g" width="16" height="16" patternUnits="userSpaceOnUse"><path d="M0 0h1v1H0z" fill="#8fb3c9" opacity=".10"/></pattern></defs>'
           f'<g clip-path="url(#c)"><rect width="640" height="320" fill="url(#n)"/><rect width="640" height="320" fill="url(#g)"/>{stars}'
           f'<g class="still"><g {cell}>{paint(spr[0][0])}</g></g>'
           f'<g class="live">{glow}{particles}{holds}{com}{fxg}</g></g></svg>')
    print('bytes: particles', len(particles), 'holds', len(holds), 'fx', len(fxg) + len(com))
    return svg

def tf3(t):
    s = f'{t / LOOP:.3f}'.rstrip('0').rstrip('.')
    return s[1:] if s.startswith('0.') else s

if __name__ == '__main__':
    svg = build()
    open('profile.svg', 'w').write(svg)
    import xml.dom.minidom, gzip
    xml.dom.minidom.parseString(svg)
    print(f'profile.svg {len(svg) / 1e6:.2f} MB raw, {len(gzip.compress(svg.encode())) / 1e6:.2f} MB gzipped, well-formed')
