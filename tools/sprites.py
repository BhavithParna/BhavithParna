"""3D subjects, ray-marched with numpy, then quantised to dithered pixel art.

Every subject is a signed distance field. A frame is rendered super-sampled, lit
(key + fill + rim + AO + specular), and each cell is snapped to a small hand-picked
colour ramp with an ordered 4x4 Bayer dither.  Output: H x W uint8 array of palette
indices, 255 = empty.
"""
import numpy as np
W, H = 160, 80
BAYER = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]) / 16 + 1 / 32

RAMPS = {
    # name: dark -> light
    'cortex': ['#2a0d16', '#541a1c', '#8a3022', '#c1502e', '#e8763f', '#f4a06c', '#f9cba0', '#fdeedd'],
    'cereb':  ['#241019', '#4c1a20', '#7a2b24', '#a8432b', '#cf6538', '#ec9460'],
    'stem':   ['#35141b', '#6e2b22', '#a84f33', '#d98457', '#f3b98e', '#fbe0c0'],
    'shell':  ['#141d33', '#2c3a55', '#5a6276', '#968f8b', '#cdbfa6', '#f4ecd8', '#fffaf0'],
    'ember':  ['#3a1319', '#7a2a20', '#c1502e', '#e8763f', '#f69d63', '#ffd0a0'],
    'steel':  ['#0f1c30', '#1a2f4d', '#2c4a70', '#4d7296', '#86a9bf', '#c9dde0'],
    'glass':  ['#07181f', '#0f3338', '#22574f', '#3c7268', '#6bb5a2', '#c4f2e2'],
    'skin':   ['#6b3418', '#a85d22', '#dd9238', '#f6bd5a', '#fbd98a', '#fff0c4'],
    'ink':    ['#0a1322', '#0a1322', '#101c30'],
    'spark':  ['#2f8f82', '#5fd0ba', '#b4fbe8', '#ffffff'],
    'rim':    ['#1d4a4d', '#3c7268', '#6bb5a2'],
    'teal':   ['#0d2329', '#1b403f', '#2c5c54', '#3c7268', '#5a9888', '#8cc6b2', '#cdeedd'],
    'terra':  ['#2a0f17', '#5a1e1c', '#8d3422', '#c1502e', '#dc7450', '#f4ad8c'],
    'print':  ['#b9ad97', '#f4ecd8', '#fffaf0'],
    'led':    ['#ff9a4d', '#fff3d6'],
}
MATS = list(RAMPS)
PAL, OFF = [], {}
for m in MATS:
    OFF[m] = len(PAL)
    PAL += RAMPS[m]
PAL = np.array(PAL)


# ---------- sdf helpers (p: N x 3) ----------
def ln(v): return np.sqrt((v * v).sum(-1))
def sph(p, c, r): return ln(p - np.array(c)) - r
def ell(p, c, r):
    q = p - np.array(c); r = np.array(r, float)
    k0 = ln(q / r); k1 = ln(q / (r * r)) + 1e-9
    return k0 * (k0 - 1) / k1
def cap(p, a, b, r, r2=None):
    a = np.array(a, float); b = np.array(b, float); r2 = r if r2 is None else r2
    h = np.clip(((p - a) @ (b - a)) / ((b - a) @ (b - a)), 0, 1)
    return ln(p - a - h[:, None] * (b - a)) - (r + (r2 - r) * h)
def box(p, c, b, r=0.):
    q = np.abs(p - np.array(c)) - (np.array(b, float) - r)
    return ln(np.maximum(q, 0)) + np.minimum(q.max(-1), 0) - r
def cyl(p, c, r, h, ax=1, rd=0.):
    q = p - np.array(c); o = [i for i in range(3) if i != ax]
    d = np.stack([np.hypot(q[:, o[0]], q[:, o[1]]) - r + rd, np.abs(q[:, ax]) - h + rd], -1)
    return np.minimum(d.max(-1), 0) + ln(np.maximum(d, 0)) - rd
def smin(a, b, k):
    h = np.clip(.5 + .5 * (b - a) / k, 0, 1)
    return b + (a - b) * h - k * h * (1 - h)
def rot(ax, deg):
    a = np.radians(deg); c, s = np.cos(a), np.sin(a)
    return np.array({'x': [[1, 0, 0], [0, c, -s], [0, s, c]], 'y': [[c, 0, s], [0, 1, 0], [-s, 0, c]],
                     'z': [[c, -s, 0], [s, c, 0], [0, 0, 1]]}[ax], float)
def uni(parts):
    """parts: list of (d, matid) -> d, mat"""
    d = np.full(len(parts[0][0]), 1e9); m = np.zeros(len(d), int)
    for dd, mm in parts:
        k = dd < d; d = np.where(k, dd, d); m = np.where(k, mm, m)
    return d, m
M = {m: i for i, m in enumerate(MATS)}


# ---------- renderer ----------
def norm(v): v = np.asarray(v, float); return v / np.linalg.norm(v)

def render(sdf, R, scale, off, shade=None, ss=4, far=6., steps=90, relax=.8, over=None,
           key=(-.55, .75, .62), rim=(.75, -.25, -.45), eps=1.2e-3, unit=1., contrast=1.):
    """R: object->camera rotation. scale: cells per unit, off: (cx,cy) cell of the origin."""
    n = ss
    ys, xs = np.mgrid[0:H * n, 0:W * n]
    sx = ((xs + .5) / n - off[0]) / scale; sy = -((ys + .5) / n - off[1]) / scale
    o = np.stack([sx.ravel(), sy.ravel(), np.full(sx.size, far / 2)], -1)
    dirv = np.array([0, 0, -1.])
    Ro = o @ R; Rd = dirv @ R          # camera -> object (R orthonormal)
    t = np.zeros(len(o)); alive = np.ones(len(o), bool); hit = np.zeros(len(o), bool)
    for _ in range(steps):
        i = np.nonzero(alive)[0]
        if not len(i): break
        d, _m = sdf(Ro[i] + t[i, None] * Rd)
        t[i] += d * relax
        h = d < eps * unit; hit[i[h]] = True; alive[i[h]] = False
        alive[i[t[i] > far]] = False
    i = np.nonzero(hit)[0]
    p = Ro[i] + t[i, None] * Rd
    _, mat = sdf(p)
    e = 2.5e-3 * unit
    g = np.stack([sdf(p + e * np.eye(3)[a])[0] - sdf(p - e * np.eye(3)[a])[0] for a in range(3)], -1)
    g /= ln(g)[:, None] + 1e-9
    nc = g @ R.T
    ao = np.ones(len(p))
    for k, w in ((.05, 1.3), (.12, .8), (.25, .45)):
        ao -= w * np.clip(k * unit - sdf(p + g * k * unit)[0], 0, None) / unit
    ao = np.clip(ao, .15, 1)
    # soft shadow for the key light
    L = norm(key); Lo = L @ R
    sh = np.ones(len(p)); ts = np.full(len(p), .03 * unit)
    for _ in range(26):
        d = sdf(p + g * .012 * unit + Lo * ts[:, None])[0]
        sh = np.minimum(sh, 9 * np.clip(d, 0, None) / ts); ts += np.clip(d, .015 * unit, .15 * unit)
    dif = np.clip(nc @ L, 0, 1) * (.25 + .75 * np.clip(sh, 0, 1))
    hv = norm(L + np.array([0, 0, 1.])); spec = np.clip(nc @ hv, 0, 1) ** 38 * sh
    sky = .5 + .5 * nc[:, 1]
    lum = (.10 + .20 * sky) * ao + .78 * dif * (.45 + .55 * ao)
    fres = np.clip(1 - nc[:, 2], 0, 1)
    rimv = np.clip(nc @ norm(rim), 0, 1) * fres ** 1.2 * ao
    info = dict(p=p, n=g, nc=nc, lum=lum, spec=spec, rim=rimv, ao=ao, mat=mat, fres=fres, em=np.zeros(len(p)))
    if shade: shade(info)
    lum = info['lum'] + info['spec'] * .55
    # ---- down-sample to cells
    cell = (i // (W * n)) // n * W + (i % (W * n)) // n
    cov = np.bincount(cell, minlength=W * H) / n ** 2
    nm = len(MATS)
    # vote on the material, weighted so small bright details survive
    wt = np.where(np.isin(info['mat'], [M['print'], M['ink'], M['led'], M['spark']]), 1.25, 1.)
    votes = np.zeros((W * H, nm)); np.add.at(votes, (cell, info['mat']), wt)
    best = votes.argmax(1)
    keep = info['mat'] == best[cell]
    cnt = np.bincount(cell[keep], minlength=W * H) + 1e-9
    av = lambda a: np.bincount(cell[keep], a[keep], minlength=W * H) / cnt
    Lc, Rc = av(lum), av(info['rim'])
    out = np.full(W * H, 255, np.uint8)
    yy, xx = np.divmod(np.arange(W * H), W)
    B = BAYER[yy % 4, xx % 4] - .5
    for k, m in enumerate(MATS):
        s = (best == k) & (cov >= .5)
        nr = len(RAMPS[m])
        v = np.clip((Lc[s] - .5) * contrast + .5, 0, 1) * (nr - 1) + B[s] * .66
        out[s] = OFF[m] + np.clip(np.round(v), 0, nr - 1).astype(int)
    lit = (cov >= .5) & (Rc + B * .22 > .30) & (best != M['spark']) & (best != M['led'])
    lv = np.clip(np.round((Rc - .30) / .22 + B * .8), 0, 2).astype(int)
    out[lit] = (OFF['rim'] + lv)[lit]
    out = out.reshape(H, W)
    if over: over(out, R, scale, off)
    return out


# ---------- 1. brain ----------
_r = np.random.default_rng(11)
_k = _r.normal(size=(40, 3)); _k /= ln(_k)[:, None]
_ph = _r.uniform(0, 2 * np.pi, 40)
def gyri(p, k):
    w = p + .035 * np.sin(p[:, [1, 2, 0]] * 6.1 + 1.3)
    return np.cos(w @ _k.T * k + _ph).sum(1) / np.sqrt(20)

def brain_sdf(k=17.5, amp=.050):
    tl = rot('z', -14)
    def f(p):
        q = p.copy(); q[:, 2] = np.abs(q[:, 2])
        c = ell(q, (.30, .10, .27), (.60, .52, .36))
        c = smin(c, ell(q, (-.12, .20, .28), (.66, .54, .40)), .12)
        c = smin(c, ell(q, (-.58, -.02, .25), (.38, .40, .33)), .14)
        t = ell((q - np.array([.10, -.36, .36])) @ tl, (0, 0, 0), (.52, .20, .25))
        fis = np.clip((t - c + .02) / .05, -1, 1)
        far = np.minimum(c, t) > .12
        d = smin(c, t, .035)
        g = np.zeros(len(p))
        n = ~far
        if n.any(): g[n] = gyri(p[n], k)
        groove = np.exp(-(g / .26) ** 2)
        d = d + np.where(far, 0., amp * groove - .012 * np.clip(np.abs(g), 0, 1.4))
        # named landmarks: central sulcus + lateral fissure
        cs = np.abs(q[:, 0] - (.10 + .28 * (q[:, 1] - .2))) - .0
        d = d + .045 * np.exp(-(cs / .028) ** 2) * (q[:, 1] > -.12)
        d = np.maximum(d, -(np.abs(p[:, 2]) - .018))
        y = p[:, 1] + .10 * (p[:, 0] + .55)
        cb = ell(p, (-.56, -.55, 0), (.34, .22, .44)) + .018 * (np.cos(y * 78) * .5 + .5)
        st = smin(cap(p, (-.10, -.45, 0), (-.20, -.80, 0), .17, .13), cap(p, (-.20, -.80, 0), (-.30, -1.12, 0), .12, .085), .05)
        return uni([(d, M['cortex']), (cb, M['cereb']), (st, M['stem'])])
    return f

def brain_frame(yaw, phase, k=17.5, scale=36.2, off=(82, 35)):
    R = rot('x', 14) @ rot('y', yaw)
    src = np.array([.55, .25, .45])
    def shade(s):
        p = s['p']; g = np.abs(gyri(p, k))
        cx = s['mat'] == M['cortex']
        cav = np.where(cx, np.clip(g / .55, 0, 1), 1.)
        s['lum'] = np.where(s['mat'] == M['stem'], s['lum'] * 1.25 + .10 + .05 * np.cos(p[:, 1] * 62), s['lum'])
        s['lum'] = s['lum'] * (.42 + .62 * cav) + np.where(cx, .05 * np.clip(g - .5, 0, 1), 0)
        # neural signal: a wave front that races through the sulci
        if phase is not None:
            dist = ln(p - src)
            for off_ in (0., .95):
                a = np.exp(-((dist - phase + off_) / .15) ** 2) * (g < .22) * cx
                on = a > .32
                s['mat'] = np.where(on, M['spark'], s['mat']); s['lum'] = np.where(on, a * 1.02, s['lum'])
                s['spec'] = np.where(on, 0, s['spec']); s['rim'] = np.where(on, 0, s['rim'])
                gl = np.exp(-((dist - phase + off_) / .20) ** 2) * (g < .5) * cx * ~on
                s['lum'] += .16 * gl
    return render(brain_sdf(k), R, scale, off, shade, relax=.62, steps=130)


# ---------- 2. quadcopter ----------
ARM = [(.80, .06, .70), (-.80, .06, .70), (.80, .06, -.70), (-.80, .06, -.70)]
def drone_sdf(p):
    q = p.copy(); q[:, 0] = np.abs(q[:, 0])
    s = np.abs(p); s[:, 1] = p[:, 1]
    body = ell(p, (0, .02, 0), (.50, .185, .40))
    body = smin(body, ell(p, (0, .10, .02), (.34, .17, .27)), .08)
    arm = cap(s, (.30, .02, .26), (.80, .06, .70), .105, .070)
    shell = smin(body, arm, .10)
    pod = cyl(s, (.80, .075, .70), .115, .085, rd=.03)
    shell = smin(shell, pod, .05)
    shaft = cyl(s, (.80, .20, .70), .055, .075, rd=.015)
    hub = cyl(s, (.80, .262, .70), .045, .03, rd=.01)
    leg = np.minimum(cap(s, (.26, -.10, .20), (.40, -.50, .24), .028), cap(s, (.40, -.50, 0), (.40, -.50, .34), .034))
    gim = cap(p, (0, -.12, .18), (0, -.24, .26), .05)
    cam = box(p, (0, -.29, .30), (.150, .125, .10), .035)
    ring = cyl(p, (0, -.29, .405), .100, .04, ax=2, rd=.012)
    lens = sph(p, (0, -.29, .385), .082)
    foot = np.where(np.abs(np.abs(s[:, 2]) - .335) < .05, M['ember'], M['steel'])
    band = np.where((ln(s[:, [0, 2]] - np.array([.80, .70])) < .30) & (ln(s[:, [0, 2]] - np.array([.80, .70])) > .19), M['ember'], M['shell'])
    # canopy detail
    cz, cx = p[:, 2], p[:, 0]
    band = np.where((p[:, 1] > .10) & (np.abs(cx) < .035) & (cz < .22), M['ember'], band)
    band = np.where((np.abs(p[:, 1] - .03) < .022) & (np.abs(cx) < .36) & (s[:, 2] > .18) & (s[:, 0] < .36), M['steel'], band)
    led = sph(s, (.80, .03, .815), .034)
    eye = np.minimum(sph(p, (-.15, .045, .385), .040), sph(p, (.15, .045, .385), .040))
    return uni([(shell, band), (shaft, M['steel']), (hub, M['ember']), (leg, foot), (gim, M['steel']),
                (cam, M['shell']), (ring, M['ink']), (lens, M['glass']), (led, M['led']), (eye, M['ink'])])

def drone_shade(s):
    p, m = s['p'], s['mat']
    r = np.hypot(p[:, 0], p[:, 1] + .29)
    k = m == M['glass']
    s['lum'] = np.where(k, np.clip(1.05 - r / .085, .30, 1.) + .5 * (np.hypot(p[:, 0] + .022, p[:, 1] + .268) < .02), s['lum'])
    s['rim'] = np.where(k | (m == M['ink']), 0, s['rim'])
    s['lum'] = np.where(m == M['steel'], s['lum'] * 1.1 + .10, s['lum'])

def drone_frame(yaw, roll, spin, dy=0., scale=46.5, off=(80, 42), pitch=25):
    R = rot('x', pitch) @ rot('z', roll) @ rot('y', yaw)
    def over(out, R, scale, off):
        # propellers: motion-blurred, dithered discs painted over the render
        yy, xx = np.mgrid[0:H, 0:W]
        B = BAYER[yy % 4, xx % 4]
        order = sorted(range(4), key=lambda i: (np.array(ARM[i]) @ R.T)[2])
        for n, i in enumerate(order):
            c = np.array(ARM[i]) + np.array([0, .275, 0]); nrm = R @ np.array([0, 1., 0])
            cc = R @ c
            X = (xx + .5 - off[0]) / scale - cc[0]; Y = -(yy + .5 - off[1]) / scale - cc[1]
            Z = -(nrm[0] * X + nrm[1] * Y) / nrm[2]
            l = np.stack([X, Y, Z], -1) @ R
            r = np.hypot(l[..., 0], l[..., 2]); a = np.arctan2(l[..., 2], l[..., 0])
            rad = .50
            sg = 1 if i in (0, 3) else -1
            ph = np.mod(sg * a - np.radians(spin + 40 * i), np.pi)      # two blades
            trail = np.clip(1 - ph / 1.55, 0, 1)                         # 0 at tail, 1 at blade
            solid = (r < rad) & (r > .06) & (np.minimum(ph, np.pi - ph) * np.maximum(r, .12) < .045)
            blur = (r < rad) & (r > .06) & (trail ** 1.3 * .62 > B)
            tip = (np.abs(r - rad) < .014) & ((yy + xx) % 2 == 0)
            g = OFF['shell']
            out[blur] = np.where(trail[blur] > .55, OFF['glass'] + 4, OFF['glass'] + 3)
            out[tip] = OFF['glass'] + 2
            out[solid] = np.where(r[solid] > rad - .10, OFF['ember'] + 3, g + 5)
    return render(drone_sdf, R, scale, (off[0], off[1] + dy), drone_shade, over=lambda o, R, s, f: over(o, R, s, f), relax=.75)


# ---------- 3. space minifigure ----------
BRICKS = [  # centre, studs x/z, ramp, base rotation, spin range, scale
    ((-33.0, 13.5, -2.), (4, 2), 'teal', (27, 34, -10), 24, .60),
    ((30.0, 36.0, -2.), (2, 2), 'terra', (28, -34, 12), -30, .66),
    ((33.5, 12.0, -2.), (3, 2), 'shell', (27, 28, 9), 24, .57),
    ((-34.0, 39.5, -2.), (2, 1), 'ember', (27, -30, 10), 34, .56),
]
def brick(p, c, studs, r):
    q = (p - np.array(c)) @ r
    hx, hz = studs[0] * 4. - .1, studs[1] * 4. - .1
    d0 = box(q, (0, 0, 0), (hx, 4.8, hz), .35)
    if d0.min() > 40: return d0
    sx = q.copy()
    for ax, n in ((0, studs[0]), (2, studs[1])):
        u = q[:, ax] / 8 + (n - 1) / 2; k = np.clip(np.round(u), 0, n - 1); sx[:, ax] = (u - k) * 8
    return np.minimum(d0, cyl(sx, (0, 5.8, 0), 2.45, 1.25, rd=.25))

def fig_sdf(raise_deg, bust=False, turn=0., iR=None):
    def f(p):
        s = p.copy(); s[:, 0] = np.abs(s[:, 0])
        parts = []
        if not bust:
            leg = box(s, (4.0, 6.6, 0), (3.75, 6.6, 3.7), .5)
            leg = np.minimum(leg, box(s, (4.0, 1.9, .9), (3.75, 1.9, 4.6), .5))
            hip = box(p, (0, 14.4, 0), (7.75, 1.5, 3.6), .4)
            boot = np.where(p[:, 1] < 3.6, M['shell'], M['ember'])
            parts += [(leg, boot), (hip, M['shell'])]
        hw = 7.9 - (p[:, 1] - 16) * .145
        q = np.stack([np.abs(p[:, 0]) - hw + .6, np.abs(p[:, 1] - 22.1) - 6.1 + .6, np.abs(p[:, 2]) - 3.9 + .6], -1)
        tor = (ln(np.maximum(q, 0)) + np.minimum(q.max(-1), 0) - .6) * .97
        parts.append((tor, M['ember']))
        for sg in (-1, 1):
            sh = np.array([sg * 7.2, 25.6, 0.])
            if sg < 0:                                     # waving arm (viewer's left)
                a = np.radians(raise_deg)
                Q = (p - sh) @ rot('z', -raise_deg) @ rot('x', 8)
            else:
                Q = (p - sh) @ rot('x', 22).T
            el = np.array([sg * 2.2, -4.8, .4]); wr = np.array([sg * 2.2, -8.2, 3.0])
            arm = smin(cap(Q, (0, 0, 0), el, 2.45, 2.35), cap(Q, el, wr, 2.35, 2.0), .6)
            ax = norm(wr - el); hc = wr + ax * 3.0
            u = norm(np.cross(ax, [1., 0, 0])); v = np.array([1., 0, 0])
            hq = Q - hc
            along, side, dep = hq @ ax, hq @ v, hq @ u
            ring = np.maximum(np.abs(np.hypot(along, side) - 2.05) - .72, np.abs(dep) - 1.55)
            ring = np.maximum(ring, -(np.maximum(np.abs(side) - 1.25, .6 - along)))   # claw opening
            wrist = cap(Q, wr, wr + ax * 1.2, 1.35)
            hand = np.minimum(ring, wrist) * .9
            parts += [(arm, M['ember']), (hand, M['steel'])]
        neck = cyl(p, (0, 28.9, 0), 3.4, .9)
        head = cyl(p, (0, 33.4, 0), 5.0, 4.3, rd=1.2)
        parts += [(neck, M['skin']), (head, M['skin'])]
        ho = ell(p, (0, 34.2, -.3), (7.7, 7.7, 7.6)); hi = ell(p, (0, 34.0, 0), (6.5, 6.6, 6.5))
        ho = np.maximum(ho, 28.4 - p[:, 1])
        shell = np.maximum(ho, -hi)
        cut = box(p, (0, 34.3, 7.5), (5.7, 3.9, 6.6), 2.2)
        shell = np.maximum(shell, -cut)
        trim = np.where(cut < .75, M['ember'], M['shell'])
        ear = cyl(s, (8.1, 34.0, -.4), 2.0, .75, ax=0, rd=.3)
        ant = np.minimum(cap(p, (7.9, 34, -.2), (8.6, 43.0, -.6), .42), sph(p, (8.6, 43.2, -.6), .95))
        parts += [(shell * .9, trim), (ear, M['steel']), (np.minimum(ant, 1e3), np.where(p[:, 1] > 42, M['led'], M['steel']))]
        tank = cap(s, (3.1, 18.5, -6.2), (3.1, 27.0, -6.2), 2.9)
        parts.append((tank, M['shell']))
        if iR is not None:                                 # bricks live in camera space so they never swing
            pc = p @ iR.T
            for c, st, ramp, (rx, ry, rz), sp, k in BRICKS:
                parts.append((k * brick(pc / k, np.array(c) / k, st, rot('z', rz) @ rot('x', rx) @ rot('y', ry + sp * turn)) * .95, M[ramp]))
        return uni(parts)
    return f

def fig_frame(yaw, raise_deg, blink=False, scale=1.62, off=(80, 74), bust=False, tilt=0., turn=0.):
    R = rot('x', 9) @ rot('z', tilt) @ rot('y', yaw)
    def shade(s):
        p, n, m = s['p'], s['n'], s['mat'].copy()
        # face print, projected on the head cylinder
        hd = (m == M['skin']) & (p[:, 2] > 0) & (np.abs(p[:, 1] - 33.4) < 4.6)
        a = np.arctan2(p[:, 0], p[:, 2]) * 5.0; y = p[:, 1]
        eye = np.hypot(np.abs(a) - 1.95, (y - 34.6) * (.85 if not blink else 3.2)) < .86
        gl = np.hypot(np.abs(a) - 1.95 + np.sign(a) * .25, y - 34.95) < .30
        mr = np.hypot(a, y - 34.0); mouth = (np.abs(mr - 3.0) < .40) & (y < 32.35)
        br = (np.abs(y - 36.35 + .10 * np.abs(np.abs(a) - 1.95)) < .28) & (np.abs(np.abs(a) - 1.95) < .95)
        if bust: m[hd & (eye | mouth | br)] = M['ink']
        if not blink and bust: m[hd & gl & eye] = M['print']
        # chest print: control panel with a live EEG trace
        ch = (m == M['ember']) & (n[:, 2] > .8) & (np.abs(p[:, 0]) < 7.5) & (p[:, 1] > 15.8) & (p[:, 1] < 28.6) & (p[:, 2] > 3)
        X, Y = p[:, 0], p[:, 1]
        panel = (np.abs(X) < 5.0) & (np.abs(Y - 22.6) < 2.7)
        m[ch & panel] = M['ink']
        xs_ = np.array([-5, -3.4, -2.6, -1.7, -.6, .4, 1.4, 2.2, 5.]); ys_ = np.array([0, 0, .7, -.5, 2.0, -1.9, .8, 0, 0])
        tr = np.interp(X, xs_, ys_); sl = np.abs(np.interp(X + .05, xs_, ys_) - np.interp(X - .05, xs_, ys_)) / .1
        m[ch & (np.abs(X) < 4.4) & (np.abs(Y - 22.5 - tr) < .36 * np.sqrt(1 + sl ** 2))] = M['spark']
        m[ch & (np.abs(Y - 18.0) < .55) & (np.abs(np.mod(X + 1.3, 2.6) - 1.3) < .62) & (np.abs(X) < 3.6)] = M['print']
        ch2 = ch & (np.abs(np.abs(X) - (6.9 - (Y - 16) * .145)) < .45)
        m[ch2] = M['print']
        k = m == M['spark']; s['lum'] = np.where(k, .75, s['lum'])
        k = m == M['ink']; s['lum'] = np.where(k, .1, s['lum']); s['spec'] = np.where(k, 0, s['spec']); s['rim'] = np.where(k, 0, s['rim'])
        bk = np.isin(m, [M['teal'], M['terra']]) | ((np.abs((p @ R.T)[:, 0]) > 21))
        g_ = np.clip((p @ R.T)[:, 0] * -.012 % 1, 0, 1)
        s['lum'] = np.where(bk & (s['nc'][:, 1] < .5) & (s['nc'][:, 2] > .3), s['lum'] + .16 * s['nc'][:, 2], s['lum'])
        s['lum'] = np.where(m == M['skin'], s['lum'] * .85 + .20, s['lum'])
        s['mat'] = m
    def face(out, R, scale, off):
        def cell(a, y, r=5.0):
            v = R @ np.array([r * np.sin(a / 5), y, r * np.cos(a / 5)])
            return v[0] * scale + off[0], off[1] - v[1] * scale
        sk = lambda x, y: OFF['skin'] <= out[y, x] < OFF['skin'] + 6
        for sg in (-1, 1):
            x, y = cell(sg * 1.95, 34.7); x = int(np.floor(x - .5)); y = int(np.floor(y - 1))
            for j in range(3):
                for i in range(2):
                    if sk(x + i, y + j) and (not blink or j == 1): out[y + j, x + i] = OFF['ink']
            if sk(x, y - 3) and sk(x + 1, y - 3): out[y - 3, x:x + 2] = OFF['skin']
        pts = [cell(a, 31.0 + .125 * a * a) for a in np.linspace(-2.9, 2.9, 60)]
        for x, y in pts:
            if sk(int(x), int(y)): out[int(y), int(x)] = OFF['ink']
    return render(fig_sdf(raise_deg, bust, turn, None if bust else R), R, scale, off, shade, over=None if bust else face, unit=12., far=90, relax=.8, steps=110)


def to_rgb(fr, z=6, bg='#060d18'):
    h = lambda c: [int(c[i:i + 2], 16) for i in (1, 3, 5)]
    lut = np.array([h(c) for c in PAL] + [[0] * 3] * (256 - len(PAL)), np.uint8); lut[255] = h(bg)
    return np.kron(lut[fr], np.ones((z, z, 1), np.uint8))

NF = 9
def frames(which):
    out = []
    for i in range(NF):
        u = i / (NF - 1); e = (1 - np.cos(np.pi * u)) / 2; c = 2 * np.pi * u
        if which == 'brain': out.append(brain_frame(-30 + 34 * e, None))
        if which == 'drone': out.append(drone_frame(-9 + 27 * e, -5 * np.sin(c / 2), 22 + 49 * i, dy=1.4 - 2.2 * np.sin(c / 2)))
        if which == 'fig': out.append(fig_frame(-24 + 14 * e, 128 + 17 * np.sin(c), blink=i == 5, turn=e))
    return np.array(out)

if __name__ == '__main__':
    import sys
    from PIL import Image
    for n in sys.argv[1:] or ['brain', 'drone', 'fig']:
        f = frames(n); np.save(f'c_{n}.npy', f); print(n, (f < 255).sum((1, 2)))
        z = [to_rgb(x, 4) for x in f]
        Image.fromarray(np.concatenate([np.concatenate(z[r:r + 3], 1) for r in (0, 3, 6)], 0)).save(f's_{n}.png')
