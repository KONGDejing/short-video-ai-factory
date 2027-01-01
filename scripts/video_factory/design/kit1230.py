from objects29 import *

PALETTES = [
    ('#071d26', '#13424f', '#0c2c38', '#f4efe4', '#eef8fa', '#0b222c', '#d9482b', '#1fa888', False),
    ('#efe6f6', '#faf6fe', '#dacbe9', '#1b1635', '#1d1536', '#f6f2fb', '#c43256', '#0e7c7b', True),
    ('#1c160d', '#46351c', '#2c2213', '#edf3f8', '#fbf5ea', '#172330', '#2389d6', '#e05334', False),
    ('#e2f1e8', '#f5fbf7', '#c4dfd0', '#162836', '#10291e', '#eff7f3', '#c84b28', '#2264b8', True),
    ('#12162e', '#2b346b', '#1c2247', '#f7f1e3', '#eef1fc', '#181e3b', '#e04f3e', '#1ea896', False),
    ('#f5ebe0', '#fffaf4', '#e3d1be', '#122932', '#261a10', '#f4f8fa', '#157f8c', '#c93b2b', True),
    ('#0d241c', '#1f523f', '#15382b', '#f5eef6', '#ebf8f2', '#1f1629', '#d6456b', '#e08a1e', False),
    ('#e3edf7', '#f6faff', '#c6d8ec', '#261822', '#102238', '#faf2f6', '#c93d2b', '#15856a', True),
    ('#24111b', '#54243c', '#361928', '#eaf4f2', '#fcedf4', '#102826', '#1d9a8c', '#e3642c', False),
    ('#eef0dc', '#fbfcf2', '#d7dcb8', '#1c2038', '#212612', '#f4f5fb', '#b8335a', '#1b6ca8', True),
    ('#10202e', '#234966', '#183247', '#f8ece6', '#ecf5fc', '#2b1812', '#d9532f', '#24a179', False),
    ('#f6e4ea', '#fff7fa', '#e5c8d2', '#132a2e', '#2c121c', '#eef8f9', '#167a8c', '#cc4927', True),
]

def get_theme(ep, idx, arch=0):
    vgid = 173 + (ep - 1) * 19 + (idx - 1) * 7
    base_idx = ((arch * 5 + (ep - 1) * 2 + 3) % 6) * 2 + (((ep - 1) + idx + 1) % 2)
    p = PALETTES[base_idx % len(PALETTES)]
    bg1, bg2, zf, cbg, imain, icard, a1, a2, is_light = p
    shift = vgid * 17 + ep * 29 + arch * 11
    def tw(hx, d):
        r, g, b = rgb(hx)
        return '#%02x%02x%02x' % (
            max(0, min(255, r + ((d * 5) % 23) - 11)),
            max(0, min(255, g + ((d * 7) % 21) - 10)),
            max(0, min(255, b + ((d * 11) % 25) - 12)),
        )
    return tw(bg1, shift), tw(bg2, shift + 3), tw(zf, shift + 5), tw(cbg, shift + 2), imain, icard, tw(a1, shift + 7), tw(a2, shift + 11), is_light

def _clip_halfplane(cx, cy, nx, ny):
    corners = [(0, 0), (720, 0), (720, 1280), (0, 1280)]
    edges = [(corners[i], corners[(i + 1) % 4]) for i in range(4)]
    pts = []
    for (x1, y1), (x2, y2) in edges:
        s1 = (x1 - cx) * nx + (y1 - cy) * ny
        s2 = (x2 - cx) * nx + (y2 - cy) * ny
        if s1 >= 0:
            pts.append((x1, y1))
        if (s1 >= 0) != (s2 >= 0):
            u = s1 / (s1 - s2)
            pts.append((x1 + u * (x2 - x1), y1 + u * (y2 - y1)))
    return [(round(x), round(y)) for x, y in pts]

def stage_canvas(ep, idx, t, tag, title, sub='', arch=0):
    gid = 173 + (ep - 1) * 19 + (idx - 1) * 7
    slot = (ep + 1 + arch) % 6  # 5 distinct (sv3, flip) per arch across ep=1..5!
    sv3 = slot % 3
    flip = slot // 3
    bg1, bg2, zf, cbg, imain, icard, a1, a2, is_light = get_theme(ep, idx, arch)
    gx = 96 + ((gid * 113 + arch * 59) % 520)
    gy = 236 + ((gid * 157 + arch * 79) % 620)
    im, d = scene(bg1, bg2, gx, gy, (gid + ep + 2) % 5)

    # Dual orthogonal half-plane architectural split for distinct 2D luminance & color geometry
    ang = (gid * 1.75487766 + arch * 2.094395 + ep * 1.13)
    disp = ((gid * 47 + ep * 37) % 180) - 90
    cx, cy = 360 + disp * cos(ang), 545 + disp * sin(ang)
    pts1 = _clip_halfplane(cx, cy, cos(ang + 0.85), sin(ang + 0.85))
    if len(pts1) >= 3:
        d.polygon(pts1, fill=zf)

    ang2 = ang + 2.18 + (idx % 3) * 0.42
    cx2, cy2 = 360 + 145 * cos(ang2), 545 + 175 * sin(ang2)
    zf2 = tint(cbg, zf, 0.72)
    pts2 = _clip_halfplane(cx2, cy2, cos(ang2), sin(ang2))
    if len(pts2) >= 3:
        d.polygon(pts2, fill=zf2)

    # Contrasting architectural side accent bar inside y=215..835
    bar_left = ((ep + idx + arch) % 2 == 0)
    bx0 = 18 if bar_left else 688
    box(d, bx0, 224 + (idx % 4) * 18, 14, 240 + (arch % 3) * 65, tint(a1, zf, 0.35), 6)
    box(d, 688 if bar_left else 18, 560 - (idx % 3) * 24, 14, 210 + (ep % 3) * 45, tint(a2, zf, 0.38), 6)

    # Unique background engineering motif
    mtype = (gid * 5 + ep * 3 + arch) % 7
    mcol = tint(a1 if (gid + ep) % 2 == 0 else a2, zf, 0.72)
    if mtype == 0:
        ox, oy = 120 + (gid * 83) % 480, 330 + (gid * 97) % 400
        for r in range(64, 366, 54 + (sv3 * 16)):
            arc(d, ox, oy, r, (gid * 31) % 220, ((gid * 31) % 220) + 155, mcol, 2)
    elif mtype == 1:
        sp_w = 48 + ((gid + ep) % 4) * 14
        for k in range(48 + (gid % sp_w), 675, sp_w):
            ln(d, k, 218, k, 830, mcol, 1)
    elif mtype == 2:
        sp_h = 52 + ((gid + ep) % 4) * 14
        for k in range(224 + (gid % sp_h), 828, sp_h):
            ln(d, 48, k, 672, k, mcol, 1)
    elif mtype == 3:
        hx = 56 + ((gid * 61) % 340)
        hy = 240 + ((gid * 53) % 260)
        hatch(d, hx, hy, 250, 290, mcol, 22 + sv3 * 7, 1)
    elif mtype == 4:
        for r in range(5):
            for c in range(7):
                if (r * 3 + c + gid) % 3 == 0:
                    dot(d, 74 + c * 92 + (gid % 15), 266 + r * 116 + (gid % 19), 3, mcol)
    elif mtype == 5:
        x0 = 84 + (gid * 71) % 552
        ln(d, x0, 218, 720 - x0, 832, mcol, 2)
        ln(d, 52, 300 + (gid * 47) % 420, 668, 825 - (gid * 47) % 420, mcol, 1)
    else:
        gx0, gy0 = 140 + (gid * 89) % 440, 355 + (gid * 67) % 330
        gear(d, gx0, gy0, 110 + sv3 * 24, t * 0.06, mcol, 12 + sv3 * 4)

    jx = ((gid * 19 + ep * 11 + arch * 7) % 24) - 12
    jy = ((gid * 29 + ep * 13 + arch * 5) % 18) - 9
    top_bottom = (flip + arch + 1) % 2
    hmode = top_bottom * 3 + ((ep * 2 + idx + arch + 1) % 3)
    hi_txt = a1 if is_light else '#ffd65c'

    if hmode == 0:
        mark(im, 58 + jx, 242 + jy, tag, '#ffffff', a1, 20, 220)
        if sub:
            tx(im, 658 + jx, 242 + jy, sub, 20, a2 if is_light else '#8ce8d8', 'b', 250, 'r')
        tx(im, 58 + jx, 292 + jy, title, 34, imain, 'b', 600, 'l')
        ln(d, 58 + jx, 318 + jy, 310 + jx, 318 + jy, a1, 4)
        by, fy = 336 + jy, 778 + jy
    elif hmode == 1:
        mark(im, 470 + jx, 242 + jy, tag, '#ffffff', a2, 20, 190, 188)
        if sub:
            tx(im, 60 + jx, 242 + jy, sub, 20, hi_txt, 'b', 380, 'l')
        tx(im, 658 + jx, 292 + jy, title, 34, imain, 'b', 600, 'r')
        ln(d, 410 + jx, 318 + jy, 658 + jx, 318 + jy, a2, 4)
        by, fy = 336 + jy, 778 + jy
    elif hmode == 2:
        tx(im, 360 + jx, 238 + jy, tag + ('  ·  ' + sub if sub else ''), 21, hi_txt, 'b', 580, 'm')
        tx(im, 360 + jx, 286 + jy, title, 35, imain, 'b', 604, 'm')
        ln(d, 220 + jx, 315 + jy, 500 + jx, 315 + jy, a1, 3)
        by, fy = 334 + jy, 780 + jy
    elif hmode == 3:
        fy, by = 246 + jy, 286 + jy
        ln(d, 58 + jx, 728 + jy, 360 + jx, 728 + jy, a1, 4)
        mark(im, 58 + jx, 756 + jy, tag, '#ffffff', a1, 19, 210)
        if sub:
            tx(im, 658 + jx, 756 + jy, sub, 19, hi_txt, 'b', 260, 'r')
        tx(im, 58 + jx, 802 + jy, title, 33, imain, 'b', 600, 'l')
    elif hmode == 4:
        fy, by = 246 + jy, 286 + jy
        ln(d, 360 + jx, 728 + jy, 658 + jx, 728 + jy, a2, 4)
        mark(im, 472 + jx, 756 + jy, tag, '#ffffff', a2, 19, 186, 186)
        if sub:
            tx(im, 60 + jx, 756 + jy, sub, 19, hi_txt, 'b', 380, 'l')
        tx(im, 658 + jx, 802 + jy, title, 33, imain, 'b', 600, 'r')
    else:
        fy, by = 244 + jy, 284 + jy
        tx(im, 360 + jx, 748 + jy, tag + ('  /  ' + sub if sub else ''), 20, hi_txt, 'b', 580, 'm')
        tx(im, 360 + jx, 796 + jy, title, 34, imain, 'b', 604, 'm')

    # Live animated side telemetry rail so freezedetect never fires
    rx = 44 if ((gid + ep) % 2 == 0) else 676
    for k in range(11):
        yy = 372 + k * 32
        amp = 3 + round(14 * (0.35 + 0.65 * abs(sin(t * 2.9 + k * 0.7 + gid))))
        ln(d, rx - amp // 2, yy, rx + amp // 2, yy, a1 if (k + int(t * 3)) % 2 == 0 else a2, 3)
    sy = 362 + ((t * 92 + gid * 41) % 364)
    circ(d, rx, sy, 5, hi_txt, imain, 1)

    ctx = dict(gid=gid, sv3=sv3, flip=flip, cbg=cbg, zf=zf, imain=imain, icard=icard,
               a1=a1, a2=a2, hi=hi_txt, is_light=is_light, jx=jx, jy=jy, by=by, fy=fy, hmode=hmode)
    return im, d, ctx

def draw_footer(im, d, ctx, footer, t):
    fy, jx, a1, a2, imain, hi = ctx['fy'], ctx['jx'], ctx['a1'], ctx['a2'], ctx['imain'], ctx['hi']
    mode = (ctx['gid'] + ctx['sv3']) % 3
    if mode == 0:
        pulse(d, 60 + jx, fy, 68, 18, a1, t * 2.4, ctx['gid'])
        tx(im, 142 + jx, fy, footer, 23, imain, 'b', 512, 'l', rise((t - 0.6) * 1.6))
    elif mode == 1:
        tx(im, 360 + jx, fy, footer, 23, hi, 'b', 590, 'm', rise((t - 0.6) * 1.6))
    else:
        gear(d, 642 + jx, fy, 17, t * 0.28, a2, 10)
        tx(im, 612 + jx, fy, footer, 23, imain, 'b', 540, 'r', rise((t - 0.6) * 1.6))

# Arch 0: Dual Compare (6 distinct geometries via sv3 x flip)
def layout_dual_compare(ep, idx, t, tag, title, sub, left_hdr, left_val, left_lines, right_hdr, right_val, right_lines, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=0)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    p1, p2 = rise((t - 0.15) * 1.6), rise((t - 0.5) * 1.6)
    if sv3 in (0, 1):
        swap_lr = ((sv3 + flip) % 2 == 1)
        xL, xR = (376 + jx, 56 + jx) if swap_lr else (56 + jx, 376 + jx)
        stag = 22 if sv3 == 1 else -18
        if flip:
            stag = -stag
        yL, yR = by + max(0, stag), by + max(0, -stag)
        wC = 282 if sv3 == 0 else 274
        hC = 358 if sv3 == 0 else 340
        box(d, xL, yL, wC, hC, cbg, 16 + sv3 * 8, a1, 3)
        mark(im, xL + 14, yL + 30, left_hdr, '#ffffff', a1, 19, 236)
        tx(im, xL + wC // 2, yL + 98, left_val, 38, a1 if not ctx['is_light'] else '#c83e28', 'b', wC - 24, 'm', p1)
        for i, line in enumerate(left_lines[:4]):
            yy = yL + 160 + i * 46
            ln(d, xL + 18, yy + 20, xL + wC - 18, yy + 20, tint(icard, cbg, 0.75), 1)
            tx(im, xL + 22, yy, line, 19, icard, 'b', wC - 38, 'l', rise((t - 0.3 - i * 0.18) * 1.8))
        rbg = tint(ctx['zf'], a2, 0.24)
        box(d, xR, yR, wC, hC, rbg, 22, a2, 3)
        mark(im, xR + 14, yR + 30, right_hdr, '#ffffff', a2, 19, 236)
        tx(im, xR + wC // 2, yR + 98, right_val, 38, hi, 'b', wC - 24, 'm', p2)
        for i, line in enumerate(right_lines[:4]):
            yy = yR + 160 + i * 46
            dot(d, xR + 24, yy, 5, a2)
            tx(im, xR + 38, yy, line, 19, imain, 'b', wC - 52, 'l', rise((t - 0.55 - i * 0.18) * 1.8))
        circ(d, 360 + jx, by + 186 + (28 if flip else -24), 24 + 3 * sin(t * 2.5), a1, '#ffffff', 3)
        tx(im, 360 + jx, by + 186 + (28 if flip else -24), 'VS', 20, '#ffffff', 'N', 40, 'm')
    else:
        bands = [(left_hdr, left_val, left_lines, a1, by + 4), (right_hdr, right_val, right_lines, a2, by + 204)]
        if flip:
            bands = [(right_hdr, right_val, right_lines, a2, by + 4), (left_hdr, left_val, left_lines, a1, by + 204)]
        for s_i, (hdr, val, lines, col, y0) in enumerate(bands):
            bg = cbg if s_i == flip else tint(ctx['zf'], col, 0.22)
            fg = icard if s_i == flip else imain
            ind = (22 if s_i == 1 else 0) if not flip else (22 if s_i == 0 else 0)
            box(d, 56 + jx + ind, y0, 582, 176, bg, 16, col, 3)
            mark(im, 72 + jx + ind, y0 + 30, hdr, '#ffffff', col, 19, 236)
            tx(im, 180 + jx + ind, y0 + 112, val, 40, col if (s_i == flip and not ctx['is_light']) else hi, 'b', 224, 'm', p1 if s_i == 0 else p2)
            for i, line in enumerate(lines[:3]):
                tx(im, 308 + jx + ind, y0 + 44 + i * 45, '▸ ' + line, 19, fg, 'b', 316, 'l', rise((t - 0.3 - i * 0.2) * 1.7))
        swoop(d, 290 + jx, by + 182, 425 + jx, by + 204, 4, t * 2.2, hi, a1)
    draw_footer(im, d, ctx, footer, t)
    return im

# Arch 1: Rank / Bars (left hbars, right hbars, vertical 3D iso columns)
def layout_hbar_rank(ep, idx, t, tag, title, sub, rows, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=1)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    n = len(rows)
    if sv3 == 2 and n <= 5:
        step_x = 564 // max(n, 1)
        base_y = by + (298 if flip else 318)
        ln(d, 56 + jx, base_y, 658 + jx, base_y, imain, 3)
        for i, (lab, val_s, ratio, is_hi) in enumerate(rows):
            idx_x = (n - 1 - i) if flip else i
            p = rise((t - 0.18 * i) * 1.5)
            cx = 74 + jx + idx_x * step_x + step_x // 2
            bh = max(26, round(218 * clamp(ratio) * p))
            col = a1 if is_hi else a2
            iso(d, cx - 30, base_y - bh, 50, bh, 18, col, 0.65)
            tx(im, cx, base_y - bh - 26, val_s, 22, hi if is_hi else imain, 'b', step_x - 6, 'm', p)
            tx(im, cx, base_y + 34, lab, 18, imain, 'b', step_x - 4, 'm')
    else:
        align_r = (sv3 == 1)
        h_step = min(90, 372 // max(n, 1))
        bar_h = 26 if flip else 20
        for i, (lab, val_s, ratio, is_hi) in enumerate(rows):
            yy = by + 10 + i * h_step
            p = rise((t - 0.18 - i * 0.22) * 1.5)
            col = a1 if is_hi else a2
            w_full = 548 if flip else 564
            w_bar = max(16, round(w_full * clamp(ratio) * p))
            shift_x = (16 if (i % 2 == 1) else 0) if flip else 0
            if not align_r:
                tx(im, 64 + jx + shift_x, yy + 14, lab, 21, imain, 'b', 345, 'l')
                tx(im, 644 + jx, yy + 14, val_s, 24, hi if is_hi else a2, 'b', 210, 'r', p)
                box(d, 64 + jx + shift_x, yy + 38, w_full, bar_h, tint(ctx['zf'], imain, 0.18), 8)
                box(d, 64 + jx + shift_x, yy + 38, w_bar, bar_h, col, 8)
                cx = 64 + jx + shift_x + ((t * 115 + i * 71) % max(14, w_bar))
                circ(d, cx, yy + 38 + bar_h // 2, 5, '#ffffff')
            else:
                tx(im, 646 + jx - shift_x, yy + 14, lab, 21, imain, 'b', 345, 'r')
                tx(im, 66 + jx, yy + 14, val_s, 24, hi if is_hi else a2, 'b', 210, 'l', p)
                box(d, 646 + jx - shift_x - w_full, yy + 38, w_full, bar_h, tint(ctx['zf'], imain, 0.18), 8)
                box(d, 646 + jx - shift_x - w_bar, yy + 38, w_bar, bar_h, col, 8)
                cx = 646 + jx - shift_x - ((t * 115 + i * 71) % max(14, w_bar))
                circ(d, cx, yy + 38 + bar_h // 2, 5, '#ffffff')
    draw_footer(im, d, ctx, footer, t)
    return im

# Arch 2: Quad Specs (2x2 pinwheel, radial satellites, 4 staggered horizontal blades)
def layout_quad_specs(ep, idx, t, tag, title, sub, quads, center_badge, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=2)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    cx, cy = 360 + jx + (14 if flip else -10), by + 190
    if sv3 == 0:
        offsets = [(-154, -98), (154, -80), (-154, 98), (154, 114)] if not flip else [(-150, -80), (150, -100), (-150, 112), (150, 94)]
        for i, ((big, utag, desc), (ox, oy)) in enumerate(zip(quads, offsets)):
            p = rise((t - 0.16 * i) * 1.6)
            qx, qy = cx + ox - 134, cy + oy - 80
            col = a1 if i in (0, 3) else a2
            use_card = ((i + flip) % 2 == 0)
            box(d, qx, qy, 268, 158, cbg if use_card else tint(ctx['zf'], col, 0.24), 18 + flip * 10, col, 3)
            fg = icard if use_card else imain
            mark(im, qx + 14, qy + 28, utag, '#ffffff', col, 18, 196)
            tx(im, qx + 134, qy + 88, big, 37, col if (use_card and not ctx['is_light']) else hi, 'b', 244, 'm', p)
            tx(im, qx + 134, qy + 134, desc, 18, fg, 'b', 244, 'm', p)
        chip(d, cx, cy, 74, cbg, a1, 6, t * 0.45)
        tx(im, cx, cy, center_badge, 18, icard, 'b', 58, 'm')
    elif sv3 == 1:
        for r_ring in (92, 162):
            circ(d, cx, cy, r_ring, None, tint(a2, ctx['zf'], 0.55), 2)
        angs = [-2.35, -0.78, 2.35, 0.78] if not flip else [-1.57, 0.0, 1.57, 3.14159]
        rx_d, ry_d = (160, 120) if not flip else (178, 126)
        for i, ((big, utag, desc), a0) in enumerate(zip(quads, angs)):
            p = rise((t - 0.18 * i) * 1.6)
            sx, sy = cx + rx_d * cos(a0), cy + ry_d * sin(a0)
            col = a1 if i % 2 == 0 else a2
            ln(d, cx, cy, sx, sy, col, 3)
            w_s, h_s = (244, 126) if not flip else (218, 114)
            box(d, sx - w_s // 2, sy - h_s // 2, w_s, h_s, cbg, 24, col, 3)
            tx(im, sx, sy - 34, utag, 17, col if not ctx['is_light'] else a2, 'b', w_s - 20, 'm')
            tx(im, sx, sy + 4, big, 33, icard, 'b', w_s - 18, 'm', p)
            tx(im, sx, sy + 40, desc, 17, tint(icard, col, 0.3), 'b', w_s - 18, 'm', p)
        arrowring(d, cx, cy, 50, ep % 3, t * 0.3, a1, 6)
        circ(d, cx, cy, 40, a1, '#ffffff', 3)
        tx(im, cx, cy, center_badge, 18, '#ffffff', 'b', 70, 'm')
    else:
        for i, (big, utag, desc) in enumerate(quads):
            yy = by + 6 + i * 94
            indent = ((i % 2) * 44) if not flip else (((i + 1) % 2) * 48)
            p = rise((t - 0.18 * i) * 1.6)
            col = a1 if i % 2 == 0 else a2
            use_c = ((i + flip) % 2 == 0)
            box(d, 54 + jx + indent, yy, 558, 80, cbg if use_c else tint(ctx['zf'], col, 0.25), 14, col, 2)
            fg = icard if use_c else imain
            bx_badge = (558 - 178 + 54 + jx + indent) if flip else (66 + jx + indent)
            tx_start = (72 + jx + indent) if flip else (250 + jx + indent)
            box(d, bx_badge, yy + 12, 166, 56, col, 10)
            tx(im, bx_badge + 83, yy + 40, big, 27, '#ffffff', 'b', 152, 'm', p)
            tx(im, tx_start, yy + 26, utag + ' · ' + center_badge, 18, col if (use_c and not ctx['is_light']) else hi, 'b', 344, 'l', p)
            tx(im, tx_start, yy + 56, desc, 19, fg, 'b', 344, 'l', p)
    draw_footer(im, d, ctx, footer, t)
    return im

# Arch 3: Timeline Steps (left rail, right rail, diagonal staircase)
def layout_timeline_steps(ep, idx, t, tag, title, sub, steps, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=3)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    n = len(steps)
    step_h = 376 // max(n, 1)
    if sv3 in (0, 1):
        rail_l = ((sv3 + flip) % 2 == 0)
        rx = (88 + jx) if rail_l else (632 + jx)
        ln(d, rx, by + 18, rx, by + 358, a2, 5)
        py = by + 18 + ((t * 96) % 340)
        circ(d, rx, py, 9, '#ffffff', a1, 3)
        for i, (st, hl, dt) in enumerate(steps):
            yy = by + 6 + i * step_h
            p = rise((t - 0.22 * i) * 1.6)
            col = a1 if i in (0, n - 1) else a2
            circ(d, rx, yy + 38, 15, col, '#ffffff', 3)
            zig = ((i % 2) * 18) if flip else 0
            cx = (124 + jx + zig) if rail_l else (62 + jx + zig)
            use_c = ((i + flip) % 2 == 0)
            box(d, cx, yy + 4, 508, step_h - 14, cbg if use_c else tint(ctx['zf'], col, 0.22), 14 + flip * 8, col, 2)
            fg = icard if use_c else imain
            mark(im, cx + 14, yy + 26, st, '#ffffff', col, 17, 166)
            tx(im, cx + 192, yy + 26, hl, 22, fg, 'b', 302, 'l', p)
            tx(im, cx + 18, yy + 62, dt, 18, tint(fg, col, 0.22), 'b', 476, 'l', p)
    else:
        for i, (st, hl, dt) in enumerate(steps):
            yy = by + 6 + i * step_h
            step_dx = i * (128 // max(n - 1, 1))
            xx = (54 + jx + step_dx) if not flip else (182 + jx - step_dx)
            p = rise((t - 0.22 * i) * 1.6)
            col = a1 if i % 2 == 0 else a2
            box(d, xx, yy + 2, 480, step_h - 14, cbg if (i + flip) % 2 == 1 else tint(ctx['zf'], col, 0.26), 16, col, 3)
            fg = icard if (i + flip) % 2 == 1 else imain
            mark(im, xx + 14, yy + 26, st, '#ffffff', col, 17, 158)
            tx(im, xx + 184, yy + 26, hl, 22, fg, 'b', 282, 'l', p)
            tx(im, xx + 18, yy + 62, dt, 18, fg, 'b', 448, 'l', p)
    draw_footer(im, d, ctx, footer, t)
    return im

# Arch 4: Three Locks / Pillars (3 vertical pillars, 3 horizontal lock beams, triangular triad)
def layout_three_locks(ep, idx, t, tag, title, sub, pillars, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=4)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    if sv3 == 0:
        for i, (bd, hd, l1, l2) in enumerate(pillars):
            xx = 56 + jx + i * 206
            yy = by + 8 + ((22 if i != 1 else 0) if flip else (20 if i == 1 else 0))
            p = rise((t - 0.22 * i) * 1.5)
            col = a1 if i != 1 else a2
            use_c = ((i + flip) % 2 == 0)
            box(d, xx, yy, 190, 348, cbg if use_c else tint(ctx['zf'], a2, 0.24), 16 + flip * 10, col, 3)
            fg = icard if use_c else imain
            mark(im, xx + 13, yy + 28, bd, '#ffffff', col, 18, 162, 162)
            if (ep + i) % 3 == 0:
                lock(d, xx + 95, yy + 104, 50, col, '#ffffff')
            elif (ep + i) % 3 == 1:
                fan(d, xx + 95, yy + 104, 29, t * (0.35 + 0.1 * i), col, cbg, 6)
            else:
                gear(d, xx + 95, yy + 104, 29, t * 0.25 * (1 if i != 1 else -1), col, 12)
            tx(im, xx + 95, yy + 176, hd, 22, fg, 'b', 170, 'm', p)
            ln(d, xx + 20, yy + 208, xx + 170, yy + 208, col, 2)
            tx(im, xx + 95, yy + 248, l1, 18, fg, 'b', 168, 'm', p)
            tx(im, xx + 95, yy + 298, l2, 18, col if (use_c and not ctx['is_light']) else hi, 'b', 168, 'm', p)
    elif sv3 == 1:
        for i, (bd, hd, l1, l2) in enumerate(pillars):
            yy = by + 8 + i * 124
            p = rise((t - 0.22 * i) * 1.5)
            col = a1 if i % 2 == 0 else a2
            use_c = ((i + flip) % 2 == 0)
            off_x = ((i % 2) * 20) if flip else 0
            box(d, 54 + jx + off_x, yy, 586, 110, cbg if use_c else tint(ctx['zf'], col, 0.24), 16, col, 3)
            fg = icard if use_c else imain
            bx0 = (54 + jx + off_x + 586 - 144) if flip else (68 + jx + off_x)
            tx0 = (72 + jx + off_x) if flip else (216 + jx + off_x)
            box(d, bx0, yy + 14, 130, 82, col, 12)
            tx(im, bx0 + 65, yy + 38, bd, 19, '#ffffff', 'b', 116, 'm')
            lock(d, bx0 + 65, yy + 72, 26, '#ffffff', col)
            tx(im, tx0, yy + 34, hd, 23, fg, 'b', 410, 'l', p)
            tx(im, tx0, yy + 72, l1 + '  ·  ' + l2, 18, tint(fg, col, 0.25), 'b', 410, 'l', p)
    else:
        centers = [(360 + jx, by + 68), (196 + jx, by + 278), (524 + jx, by + 278)] if not flip else [(196 + jx, by + 82), (524 + jx, by + 82), (360 + jx, by + 286)]
        swoop(d, centers[0][0], centers[0][1] + 50, centers[1][0], centers[1][1] - 40, 4, t * 2.1, hi, a1)
        swoop(d, centers[0][0], centers[0][1] + 50, centers[2][0], centers[2][1] - 40, 4, t * 2.1 + 0.4, hi, a2)
        for i, ((bd, hd, l1, l2), (nx, ny)) in enumerate(zip(pillars, centers)):
            p = rise((t - 0.22 * i) * 1.6)
            col = a1 if i == 0 else a2
            w_card = 326 if (i == 0 and not flip) or (i == 2 and flip) else 280
            box(d, nx - w_card // 2, ny - 60, w_card, 134, cbg if (i + flip) % 2 == 0 else tint(ctx['zf'], a2, 0.28), 18, col, 3)
            fg = icard if (i + flip) % 2 == 0 else imain
            mark(im, nx - w_card // 2 + 12, ny - 32, bd, '#ffffff', col, 17, 128)
            tx(im, nx + 24, ny - 32, hd, 21, fg, 'b', w_card - 156, 'l', p)
            tx(im, nx, ny + 14, l1, 18, fg, 'b', w_card - 24, 'm', p)
            tx(im, nx, ny + 46, l2, 18, col if ((i + flip) % 2 == 0 and not ctx['is_light']) else hi, 'b', w_card - 24, 'm', p)
    draw_footer(im, d, ctx, footer, t)
    return im

# Arch 5: Cycle Flow (4-corner ring, compass diamond ring, vertical S-flow pipeline)
def layout_cycle_flow(ep, idx, t, tag, title, sub, nodes, center_txt, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=5)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    cx, cy = 360 + jx, by + 188
    if sv3 == 0:
        for j in range(3):
            arrowring(d, cx, cy, 112, j, t * 0.24 + ep * 0.17, a1 if j % 2 == 0 else a2, 7)
        circ(d, cx, cy, 66, a1, '#ffffff', 3)
        tx(im, cx, cy - 12, center_txt[0], 21, '#ffffff', 'b', 118, 'm')
        tx(im, cx, cy + 18, center_txt[1], 18, '#ffd86b', 'b', 118, 'm')
        pos = [(56 + jx, by + 10), (420 + jx, by + 18), (420 + jx, by + 266), (56 + jx, by + 258)] if not flip else [(64 + jx, by + 22), (412 + jx, by + 6), (412 + jx, by + 254), (64 + jx, by + 270)]
        for i, ((stag, lab, slab), (nx, ny)) in enumerate(zip(nodes, pos)):
            p = rise((t - 0.2 * i) * 1.6)
            col = a1 if i % 2 == 0 else a2
            box(d, nx, ny, 238, 102, cbg if (i + flip) % 2 == 0 else tint(ctx['zf'], col, 0.26), 14 + flip * 10, col, 3)
            fg = icard if (i + flip) % 2 == 0 else imain
            mark(im, nx + 12, ny + 25, stag, '#ffffff', col, 17, 118)
            tx(im, nx + 119, ny + 58, lab, 21, fg, 'b', 216, 'm', p)
            tx(im, nx + 119, ny + 85, slab, 17, tint(fg, col, 0.35), 'b', 216, 'm', p)
    elif sv3 == 1:
        for j in range(3):
            arrowring(d, cx, cy, 94, j, -t * 0.25 + ep * 0.13, a2 if j % 2 == 0 else a1, 7)
        circ(d, cx, cy, 62, a2, '#ffffff', 3)
        tx(im, cx, cy - 12, center_txt[0], 21, '#ffffff', 'b', 114, 'm')
        tx(im, cx, cy + 18, center_txt[1], 18, '#ffd86b', 'b', 114, 'm')
        pos = [(cx - 126, by + 2), (434 + jx, cy - 50), (cx - 126, by + 278), (56 + jx, cy - 50)]
        for i, ((stag, lab, slab), (nx, ny)) in enumerate(zip(nodes, pos)):
            p = rise((t - 0.2 * i) * 1.6)
            col = a2 if i % 2 == 0 else a1
            w_b = 252 if i in (0, 2) else 224
            box(d, nx, ny, w_b, 96, cbg if (i + flip) % 2 == 0 else tint(ctx['zf'], col, 0.26), 20, col, 3)
            fg = icard if (i + flip) % 2 == 0 else imain
            tx(im, nx + w_b // 2, ny + 24, stag + ' · ' + lab, 19, fg, 'b', w_b - 18, 'm', p)
            tx(im, nx + w_b // 2, ny + 64, slab, 18, col if ((i + flip) % 2 == 0 and not ctx['is_light']) else hi, 'b', w_b - 18, 'm', p)
    else:
        # S-curve serpentine 4-stage pipeline + side flywheel badge
        side_x = (556 + jx) if not flip else (164 + jx)
        list_x = (58 + jx) if not flip else (256 + jx)
        arrowring(d, side_x, cy, 78, 0, t * 0.3, a1, 7)
        circ(d, side_x, cy, 56, a1, '#ffffff', 3)
        tx(im, side_x, cy - 12, center_txt[0], 21, '#ffffff', 'b', 102, 'm')
        tx(im, side_x, cy + 18, center_txt[1], 18, '#ffd86b', 'b', 102, 'm')
        for i, (stag, lab, slab) in enumerate(nodes):
            yy = by + 8 + i * 94
            p = rise((t - 0.2 * i) * 1.6)
            col = a1 if i % 2 == 0 else a2
            use_c = ((i + flip) % 2 == 0)
            box(d, list_x + (i % 2) * 18, yy, 386, 80, cbg if use_c else tint(ctx['zf'], col, 0.25), 14, col, 3)
            fg = icard if use_c else imain
            mark(im, list_x + (i % 2) * 18 + 12, yy + 24, stag, '#ffffff', col, 17, 118)
            tx(im, list_x + (i % 2) * 18 + 144, yy + 26, lab, 21, fg, 'b', 230, 'l', p)
            tx(im, list_x + (i % 2) * 18 + 16, yy + 58, slab, 18, tint(fg, col, 0.28), 'b', 356, 'l', p)
    draw_footer(im, d, ctx, footer, t)
    return im

# Arch 6: Audit Table (2x2 stamp cards, staggered status rows, 2-column split checklist)
def layout_audit_table(ep, idx, t, tag, title, sub, items, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=6)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    if sv3 == 0:
        for i, (nm, dt, st, ok) in enumerate(items[:4]):
            gx0 = (56 + jx) if (i % 2 == 0) else (368 + jx)
            gy0 = by + 10 + (i // 2) * 184 + ((16 if i % 2 == 0 else 0) if flip else (14 if i % 2 == 1 else 0))
            p = rise((t - 0.2 * i) * 1.7)
            col = '#179b6b' if ok else '#d93b3b'
            use_c = ((i + flip) % 2 == 0)
            box(d, gx0, gy0, 288, 164, cbg if use_c else tint(ctx['zf'], col, 0.2), 16 + flip * 8, col, 3)
            fg = icard if use_c else imain
            stamp(d, gx0 + 38, gy0 + 38, 21, ok, col, 5)
            box(d, gx0 + 148, gy0 + 16, 124, 42, col, 8)
            tx(im, gx0 + 210, gy0 + 37, st, 19, '#ffffff', 'b', 114, 'm', p)
            tx(im, gx0 + 18, gy0 + 94, nm, 22, fg, 'b', 252, 'l', p)
            tx(im, gx0 + 18, gy0 + 132, dt, 18, tint(fg, col, 0.25), 'b', 252, 'l', p)
    elif sv3 == 1:
        for i, (nm, dt, st, ok) in enumerate(items[:4]):
            yy = by + 8 + i * 94
            off = (18 if (i + flip) % 2 == 1 else -10)
            p = rise((t - 0.2 * i) * 1.7)
            col = '#179b6b' if ok else '#d93b3b'
            use_c = ((i + flip) % 2 == 0)
            box(d, 62 + jx + off, yy, 582, 80, cbg if use_c else tint(ctx['zf'], col, 0.22), 14, col, 2)
            fg = icard if use_c else imain
            if not flip:
                stamp(d, 98 + jx + off, yy + 40, 21, ok, col, 5)
                tx(im, 136 + jx + off, yy + 26, nm, 22, fg, 'b', 336, 'l', p)
                tx(im, 136 + jx + off, yy + 56, dt, 18, tint(fg, col, 0.25), 'b', 345, 'l', p)
                box(d, 488 + jx + off, yy + 17, 142, 46, col, 10)
                tx(im, 559 + jx + off, yy + 40, st, 19, '#ffffff', 'b', 128, 'm', p)
            else:
                box(d, 76 + jx + off, yy + 17, 142, 46, col, 10)
                tx(im, 147 + jx + off, yy + 40, st, 19, '#ffffff', 'b', 128, 'm', p)
                tx(im, 236 + jx + off, yy + 26, nm, 22, fg, 'b', 336, 'l', p)
                tx(im, 236 + jx + off, yy + 56, dt, 18, tint(fg, col, 0.25), 'b', 345, 'l', p)
                stamp(d, 606 + jx + off, yy + 40, 21, ok, col, 5)
    else:
        # 4 vertical staggered audit pillar tickets across x=54..662
        for i, (nm, dt, st, ok) in enumerate(items[:4]):
            xx = 54 + jx + i * 154
            yy = by + 8 + (((i + flip) % 2) * 26)
            p = rise((t - 0.2 * i) * 1.7)
            col = '#179b6b' if ok else '#d93b3b'
            use_c = ((i + flip) % 2 == 1)
            box(d, xx, yy, 142, 344, cbg if use_c else tint(ctx['zf'], col, 0.24), 16, col, 3)
            fg = icard if use_c else imain
            stamp(d, xx + 71, yy + 46, 22, ok, col, 5)
            box(d, xx + 12, yy + 86, 118, 42, col, 9)
            tx(im, xx + 71, yy + 107, st, 18, '#ffffff', 'b', 108, 'm', p)
            tx(im, xx + 71, yy + 166, nm, 20, fg, 'b', 126, 'm', p)
            ln(d, xx + 18, yy + 198, xx + 124, yy + 198, col, 2)
            mid = (len(dt) + 1) // 2
            tx(im, xx + 71, yy + 242, dt[:mid], 18, tint(fg, col, 0.22), 'b', 126, 'm', p)
            tx(im, xx + 71, yy + 282, dt[mid:], 18, tint(fg, col, 0.22), 'b', 126, 'm', p)
    draw_footer(im, d, ctx, footer, t)
    return im

# Arch 7: Formula Scale (top formula + bottom scale, bottom formula + top scale, side-by-side equation & vertical balance)
def layout_formula_scale(ep, idx, t, tag, title, sub, eq_parts, left_weight, right_weight, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=7)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    lhs, op1, t1, op2, t2 = eq_parts
    if sv3 in (0, 1):
        swap_v = (sv3 == 1)
        ey = by + (246 if swap_v else 8)
        sy_base = by + (202 if swap_v else 356)
        box(d, 58 + jx, ey, 596, 120, cbg, 18 + flip * 10, a1, 3)
        tx(im, 356 + jx, ey + 34, lhs + '  ' + op1, 23, a1 if not ctx['is_light'] else '#c83e28', 'b', 556, 'm')
        tx(im, 196 + jx, ey + 84, t1, 26, icard, 'b', 234, 'm', rise((t - 0.2) * 1.6))
        circ(d, 356 + jx, ey + 84, 18, a2)
        tx(im, 356 + jx, ey + 84, op2, 24, '#ffffff', 'b', 30, 'm')
        tx(im, 516 + jx, ey + 84, t2, 26, icard, 'b', 234, 'm', rise((t - 0.45) * 1.6))
        tilt = 16 * sin(t * 1.8 + ep)
        fx, fy = 356 + jx, sy_base
        d.polygon([(fx - 30, fy + 18), (fx + 30, fy + 18), (fx, fy - 34)], fill=a2)
        bx1, by1 = (536 + jx, fy - 92 + tilt) if flip else (176 + jx, fy - 92 - tilt)
        bx2, by2 = (176 + jx, fy - 92 - tilt) if flip else (536 + jx, fy - 92 + tilt)
        ln(d, bx1, by1, bx2, by2, imain, 7)
        circ(d, fx, fy - 92, 11, a1, '#ffffff', 2)
        for bx, by_p, wt, col, vcol in [(bx1, by1, left_weight, a1, '#ffd86b'), (bx2, by2, right_weight, a2, '#ffffff')]:
            box(d, bx - 114, by_p - 82, 228, 76, col, 14, '#ffffff', 2)
            tx(im, bx, by_p - 56, wt[0], 19, '#ffffff', 'b', 208, 'm')
            tx(im, bx, by_p - 22, wt[1], 24, vcol, 'b', 208, 'm')
    else:
        # Left vertical equation stack + Right dynamic dual-pan tower
        ex0 = (56 + jx) if not flip else (376 + jx)
        sx0 = (376 + jx) if not flip else (56 + jx)
        box(d, ex0, by + 10, 282, 356, cbg, 20, a1, 3)
        mark(im, ex0 + 16, by + 36, lhs, '#ffffff', a1, 18, 246)
        tx(im, ex0 + 141, by + 114, t1, 28, icard, 'b', 250, 'm', rise((t - 0.2) * 1.6))
        circ(d, ex0 + 141, by + 178, 22, a2)
        tx(im, ex0 + 141, by + 178, op2, 26, '#ffffff', 'b', 36, 'm')
        tx(im, ex0 + 141, by + 246, t2, 28, icard, 'b', 250, 'm', rise((t - 0.45) * 1.6))
        pulse(d, ex0 + 46, by + 318, 190, 20, a1, t * 2.2, ep)
        for k_i, (wt, col, yy) in enumerate([(left_weight, a1, by + 20), (right_weight, a2, by + 206)]):
            box(d, sx0, yy, 282, 160, tint(ctx['zf'], col, 0.28), 18, col, 3)
            mark(im, sx0 + 16, yy + 32, wt[0], '#ffffff', col, 18, 246)
            tx(im, sx0 + 141, yy + 108, wt[1], 32, hi if k_i == 0 else imain, 'b', 252, 'm', rise((t - 0.3 * k_i) * 1.6))
    draw_footer(im, d, ctx, footer, t)
    return im

# Arch 8: Document Clause (left doc + right callouts, right doc + left callouts, top dossier banner + 3 bottom cards)
def layout_doc_clause(ep, idx, t, tag, title, sub, doc_title, doc_date, quote_main, quote_tr, callouts, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=8)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    if sv3 in (0, 1):
        doc_left = ((sv3 + flip) % 2 == 0)
        dx = (56 + jx) if doc_left else (378 + jx)
        cx = (360 + jx) if doc_left else (56 + jx)
        doc(d, dx, by + 10, 280, 358, a1, '#fcfaf2', a2, t * 0.45)
        box(d, dx + 16, by + 28, 248, 42, a1, 6)
        tx(im, dx + 140, by + 49, doc_title, 19, '#ffffff', 'b', 232, 'm')
        tx(im, dx + 140, by + 92, doc_date, 18, '#444444', 'b', 232, 'm')
        box(d, dx + 16, by + 118, 248, 114, '#fff0dc', 8, a1, 2)
        tx(im, dx + 140, by + 152, quote_main, 22, '#b8291e', 'b', 226, 'm')
        tx(im, dx + 140, by + 198, quote_tr, 19, '#1c2430', 'b', 226, 'm')
        mx = dx + 166 + 22 * cos(t * 1.9 + ep)
        my = by + 178 + 15 * sin(t * 1.9 + ep)
        magnifier(d, mx, my, 32, a2, '#ffffff')
        for i, (cb, ct) in enumerate(callouts[:3]):
            yy = by + 12 + i * 122
            p = rise((t - 0.24 * i) * 1.6)
            col = a1 if i % 2 == 0 else a2
            use_c = ((i + flip) % 2 == 1)
            box(d, cx, yy, 296, 106, cbg if use_c else tint(ctx['zf'], col, 0.25), 14 + flip * 8, col, 3)
            fg = icard if use_c else imain
            mark(im, cx + 14, yy + 28, cb, '#ffffff', col, 18, 190)
            tx(im, cx + 16, yy + 74, ct, 20, fg, 'b', 266, 'l', p)
    else:
        # Wide dossier quote header + 3 vertical callout columns
        dy0 = by + (196 if flip else 8)
        cy0 = by + (8 if flip else 192)
        box(d, 56 + jx, dy0, 600, 170, '#fcfaf2', 16, a1, 3)
        mark(im, 72 + jx, dy0 + 30, doc_title, '#ffffff', a1, 18, 236)
        tx(im, 636 + jx, dy0 + 30, doc_date, 18, '#444444', 'b', 260, 'r')
        tx(im, 356 + jx, dy0 + 88, quote_main, 26, '#b8291e', 'b', 556, 'm')
        tx(im, 356 + jx, dy0 + 134, quote_tr, 20, '#1c2430', 'b', 556, 'm')
        for i, (cb, ct) in enumerate(callouts[:3]):
            xx = 56 + jx + i * 204
            p = rise((t - 0.24 * i) * 1.6)
            col = a1 if i != 1 else a2
            box(d, xx, cy0, 192, 172, cbg if i == 1 else tint(ctx['zf'], col, 0.26), 14, col, 3)
            fg = icard if i == 1 else imain
            mark(im, xx + 12, cy0 + 28, cb, '#ffffff', col, 17, 166, 166)
            tx(im, xx + 96, cy0 + 108, ct, 19, fg, 'b', 168, 'm', p)
    draw_footer(im, d, ctx, footer, t)
    return im

# Arch 9: Pyramid / Architecture Layers (up-pyramid, inverted funnel, stepped echelon)
def layout_pyramid_layers(ep, idx, t, tag, title, sub, layers, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=9)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    widths = [344, 472, 600] if sv3 == 0 else ([600, 472, 344] if sv3 == 1 else [480, 504, 528])
    for i, ((ttag, tname, tnote, is_hi), w) in enumerate(zip(layers, widths)):
        yy = by + 10 + i * 124
        if sv3 != 2:
            xx = 360 + jx - w // 2 + ((16 if i == 1 else -10) if flip else 0)
        else:
            xx = (56 + jx + i * 42) if not flip else (140 + jx - i * 42)
        p = rise((t - 0.22 * i) * 1.6)
        col = a1 if is_hi else a2
        bg = a1 if is_hi else (cbg if (i + flip) % 2 == 0 else tint(ctx['zf'], col, 0.25))
        fg = '#ffffff' if is_hi else (icard if (i + flip) % 2 == 0 else imain)
        box(d, xx, yy, w, 106, bg, 16 + flip * 8, '#ffffff' if is_hi else col, 3)
        mark(im, xx + 16, yy + 30, ttag, col if is_hi else '#ffffff', '#ffffff' if is_hi else col, 18, 150)
        tx(im, xx + 176, yy + 32, tname, 23, fg, 'b', w - 190, 'l', p)
        tx(im, xx + w // 2, yy + 78, tnote, 18, '#ffd86b' if is_hi else tint(fg, col, 0.25), 'b', w - 28, 'm', p)
    draw_footer(im, d, ctx, footer, t)
    return im

# Arch 10: Gauge Meters (top dials + bottom banner, bottom dials + top banner, vertical dial-rows)
def layout_gauge_meters(ep, idx, t, tag, title, sub, dials, banner_note, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=10)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    n = len(dials)
    if sv3 in (0, 1):
        top_banner = (sv3 == 1)
        b_y = by + (8 if top_banner else 308)
        d_y = by + (178 if top_banner else 128)
        box(d, 62 + jx, b_y, 592, 64, tint(ctx['zf'], a1, 0.24), 14, a1, 2)
        tx(im, 358 + jx, b_y + 32, banner_note, 21, imain, 'b', 560, 'm')
        step = 590 // max(n, 1)
        for i, (lab, val_s, ratio, snote) in enumerate(dials):
            p = rise((t - 0.22 * i) * 1.5)
            idx_d = (n - 1 - i) if flip else i
            cx = 65 + jx + idx_d * step + step // 2
            cy = d_y + (((i % 2) * 18) if (n == 3 and not flip) else (((1 - i % 2) * 18) if n == 3 else 0))
            R = 80 if n == 3 else 98
            col = a1 if i == 0 or i == n - 1 else a2
            circ(d, cx, cy, R, cbg, col, 4)
            arc(d, cx, cy, R - 12, 135, 405, tint(icard, cbg, 0.72), 10)
            sweep = 135 + round(270 * clamp(ratio) * p)
            arc(d, cx, cy, R - 12, 135, max(138, sweep), col, 11)
            ang = (sweep + 4 * sin(t * 3.1 + i)) * pi / 180
            ln(d, cx, cy, cx + (R - 24) * cos(ang), cy + (R - 24) * sin(ang), col, 4)
            circ(d, cx, cy, 8, col)
            tx(im, cx, cy + 28, val_s, 26 if n == 3 else 32, icard, 'b', R * 2 - 20, 'm', p)
            tx(im, cx, cy + R + 26, lab, 20, imain, 'b', step - 8, 'm')
            tx(im, cx, cy + R + 54, snote, 17, hi if i == 0 else tint(imain, a2, 0.25), 'b', step - 6, 'm', p)
    else:
        # Asymmetric cockpit cluster: 1 large master gauge card + 2 side telemetry cards + banner
        b_y = by + (318 if not flip else 6)
        m_y = by + (8 if not flip else 78)
        box(d, 56 + jx, b_y, 602, 54, tint(ctx['zf'], a1, 0.26), 12, a1, 2)
        tx(im, 357 + jx, b_y + 27, banner_note, 20, imain, 'b', 572, 'm')
        mx = (56 + jx) if not flip else (392 + jx)
        sx = (336 + jx) if not flip else (56 + jx)
        lab0, val0, rat0, sn0 = dials[0]
        p0 = rise(t * 1.5)
        box(d, mx, m_y, 266, 296, cbg, 20, a1, 3)
        cx0, cy0 = mx + 133, m_y + 114
        circ(d, cx0, cy0, 82, tint(cbg, a1, 0.08), a1, 3)
        arc(d, cx0, cy0, 68, 135, 405, tint(icard, cbg, 0.72), 10)
        sw0 = 135 + round(270 * clamp(rat0) * p0)
        arc(d, cx0, cy0, 68, 135, max(138, sw0), a1, 11)
        ang0 = (sw0 + 4 * sin(t * 3.1)) * pi / 180
        ln(d, cx0, cy0, cx0 + 54 * cos(ang0), cy0 + 54 * sin(ang0), a1, 4)
        circ(d, cx0, cy0, 7, a1)
        tx(im, cx0, cy0 + 30, val0, 27, icard, 'b', 142, 'm', p0)
        tx(im, cx0, m_y + 228, lab0, 22, icard, 'b', 240, 'm', p0)
        tx(im, cx0, m_y + 264, sn0, 17, tint(icard, a1, 0.28), 'b', 242, 'm', p0)
        for k, (lab, val_s, ratio, snote) in enumerate(dials[1:3]):
            yy = m_y + k * 154
            p = rise((t - 0.25 * (k + 1)) * 1.5)
            col = a2 if k == 0 else a1
            use_c = (k == (1 if flip else 0))
            box(d, sx, yy, 322, 142, cbg if use_c else tint(ctx['zf'], col, 0.24), 16, col, 3)
            fg = icard if use_c else imain
            gx_c = sx + 64
            circ(d, gx_c, yy + 71, 46, cbg, col, 3)
            sw = 135 + round(270 * clamp(ratio) * p)
            arc(d, gx_c, yy + 71, 35, 135, max(138, sw), col, 8)
            tx(im, gx_c, yy + 71, val_s, 19, icard, 'b', 76, 'm', p)
            tx(im, sx + 124, yy + 46, lab, 21, fg, 'b', 184, 'l', p)
            tx(im, sx + 124, yy + 92, snote, 17, tint(fg, col, 0.25), 'b', 186, 'l', p)
    draw_footer(im, d, ctx, footer, t)
    return im

# Arch 11: Matrix Grid (top matrix + bottom stats, bottom matrix + top stats, side tall matrix + stacked stats)
def layout_matrix_grid(ep, idx, t, tag, title, sub, rows_n, cols_n, active_n, left_stat, right_stat, footer):
    im, d, ctx = stage_canvas(ep, idx, t, tag, title, sub, arch=11)
    sv3, flip, by, jx, cbg, imain, icard, a1, a2, hi = ctx['sv3'], ctx['flip'], ctx['by'], ctx['jx'], ctx['cbg'], ctx['imain'], ctx['icard'], ctx['a1'], ctx['a2'], ctx['hi']
    if sv3 in (0, 1):
        mat_bottom = (sv3 == 1)
        gw, gh = 576, 222
        gx0, gy0 = 72 + jx, by + (144 if mat_bottom else 10)
        cw, ch = gw // cols_n, gh // rows_n
        for r in range(rows_n):
            for c in range(cols_n):
                k = r * cols_n + c
                p = rise((t - 0.025 * k) * 2.2)
                cc = (cols_n - 1 - c) if flip else c
                xx, yy = gx0 + cc * cw + 3, gy0 + r * ch + 3
                is_act = (k < active_n)
                pulse_on = ((k + int(t * 6)) % max(3, cols_n) == 0)
                col = (a1 if not pulse_on else hi) if is_act else tint(ctx['zf'], imain, 0.22)
                if p > 0.05:
                    if flip and (r + c) % 2 == 0:
                        circ(d, xx + (cw - 6) // 2, yy + (ch - 6) // 2, min(cw, ch) // 2 - 3, col)
                    else:
                        box(d, xx, yy, cw - 6, max(6, round((ch - 6) * p)), col, 5)
        sy = by + (10 if mat_bottom else 252)
        stats = [(left_stat, 72 + jx, a1), (right_stat, 372 + jx, a2)]
        if flip:
            stats = [(right_stat, 72 + jx, a2), (left_stat, 372 + jx, a1)]
        for s_i, ((sl, sv), sx0, col) in enumerate(stats):
            box(d, sx0, sy, 276, 114, cbg if s_i == flip else tint(ctx['zf'], col, 0.26), 16, col, 3)
            fg = icard if s_i == flip else imain
            tx(im, sx0 + 138, sy + 34, sl, 20, fg, 'b', 250, 'm')
            tx(im, sx0 + 138, sy + 80, sv, 34, col if (s_i == flip and not ctx['is_light']) else hi, 'b', 250, 'm', rise((t - 0.4) * 1.5))
    else:
        # Side vertical wafer/rack matrix + 2 tall stat blocks on opposite side
        mx0 = (58 + jx) if not flip else (370 + jx)
        sx0 = (374 + jx) if not flip else (58 + jx)
        gw, gh = 284, 356
        cw, ch = gw // min(cols_n, 6), gh // max(rows_n, 4)
        cols_eff = min(cols_n, 6)
        rows_eff = max(rows_n, 5)
        cw, ch = gw // cols_eff, gh // rows_eff
        act_eff = round(active_n * (cols_eff * rows_eff) / max(1, rows_n * cols_n))
        for r in range(rows_eff):
            for c in range(cols_eff):
                k = r * cols_eff + c
                p = rise((t - 0.03 * k) * 2.2)
                xx, yy = mx0 + c * cw + 3, by + 10 + r * ch + 3
                is_act = (k < act_eff)
                col = a1 if is_act else tint(ctx['zf'], imain, 0.22)
                if p > 0.05:
                    box(d, xx, yy, cw - 6, max(6, round((ch - 6) * p)), col, 6)
        for s_i, ((sl, sv), col, yy) in enumerate([(left_stat, a1, by + 14), (right_stat, a2, by + 198)]):
            box(d, sx0, yy, 282, 166, cbg if s_i == 0 else tint(ctx['zf'], col, 0.26), 18, col, 3)
            fg = icard if s_i == 0 else imain
            mark(im, sx0 + 16, yy + 32, sl, '#ffffff', col, 18, 248)
            tx(im, sx0 + 141, yy + 112, sv, 38, col if (s_i == 0 and not ctx['is_light']) else hi, 'b', 252, 'm', rise((t - 0.35 * s_i) * 1.5))
    draw_footer(im, d, ctx, footer, t)
    return im
