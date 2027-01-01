#!/usr/bin/env python3
"""GPU 70 Wan I2V 3D dark-studio hardware cover generator for ai5_1231."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

os.umask(0o077)
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(ROOT / 'backend') not in sys.path:
    sys.path.insert(0, str(ROOT / 'backend'))

import editor
from services import factory_gpu_client as client

TZ = ZoneInfo('Asia/Shanghai')

COVERS = {
    '1': {
        'line1': '精炼铜加征15%门槛',
        'line2': 'AI算力电费层层转嫁',
        'anchor': '2027至2028阶梯调升至30%  ·  数据中心母排成本转嫁下游租户',
        'prompt': (
            'Macro commercial hardware product cinematography in pitch-black studio, '
            'top forty-two percent pure dark negative space, heavy CNC milled copper high-current busbars '
            'bolted into an open eight-GPU liquid-cooled AI server sled in lower center, '
            'subtle flowing cyan coolant light pulses and warm molten copper rim reflections on brushed metal, '
            'ultra-sharp 8k industrial macro lens, subtle camera dolly'
        ),
    },
    '2': {
        'line1': '自研芯出货追平绿厂',
        'line2': '算力格局双层大洗牌',
        'anchor': '2027出货冲击950万颗  ·  博通甲骨文157亿美元定制芯长约',
        'prompt': (
            'Macro semiconductor studio cinematography in pitch-black room, '
            'top forty-two percent pure dark negative space, exposed 2.5D silicon interposer with central '
            'custom AI ASIC die and eight HBM memory stacks facing a heavy copper-finned GPU compute module '
            'on dark optical test bench, crisp cyan data light traces and warm gold rim reflections on micro-circuits, '
            'ultra-sharp 8k macro photography, subtle specular light shift'
        ),
    },
    '3': {
        'line1': '576台算力机柜被彻查',
        'line2': '跨区串货红利加速终结',
        'anchor': '1.62亿美元服务器溯源核查  ·  东南亚45亿美元机房合规重定价',
        'prompt': (
            'Dark industrial data center hardware macro cinematography in pitch-black studio, '
            'top forty-two percent pure dark negative space, high-density matte-black AI compute server rack blades '
            'in lower center with glowing cyan optical fiber transceivers and a crisp amber optical inspection '
            'light beam sweeping across brushed aluminum server bezels, dramatic rim lighting, ultra-sharp 8k studio shot'
        ),
    },
    '4': {
        'line1': '936项进口税率新调整',
        'line2': '国产芯片装备迎窗口期',
        'anchor': '2027元旦税则调整落地  ·  关键光刻材料与精密零部件降本突围',
        'prompt': (
            'Macro semiconductor lithography equipment cinematography in pitch-black studio, '
            'top forty-two percent pure dark negative space, 300mm rainbow iridescent patterned silicon wafer '
            'on precision steel vacuum chuck beneath a multi-element quartz DUV projection lens barrel in lower center, '
            'subtle cyan ultraviolet optical beam reflection and warm gold rim highlights across micro-dies, '
            'ultra-sharp 8k industrial macro'
        ),
    },
    '5': {
        'line1': '豪掷32亿美元自建电厂',
        'line2': '北美超算掀起脱网潮',
        'anchor': '得州1GW燃气轮机15年锁电长约  ·  算力尽头转向自备电源抢电战',
        'prompt': (
            'Macro industrial power and AI hardware cinematography in pitch-black studio, '
            'top forty-two percent pure dark negative space, precision titanium gas-turbine rotor blades '
            'coupled via glowing high-voltage copper busbars into a liquid-cooled AI supercomputer cabinet '
            'in lower center, warm amber turbine rim glow meeting cool cyan server LEDs, subtle rotor gleam, '
            'ultra-sharp 8k commercial macro'
        ),
    },
}


def live_beijing_date() -> str:
    return dt.datetime.now(TZ).strftime('%Y.%m.%d')


def _studio_canvas(w: int = 1440, h: int = 2560, left_rgb=(18, 175, 225), right_rgb=(235, 118, 34)) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    arr = np.zeros((h, w, 3), dtype=np.float32)
    arr[:, :] = np.array([4.0, 8.0, 17.0], dtype=np.float32)
    # Dual rim-light pools strictly below y = 42% (y > 1075)
    gate = np.clip((yy - 1040.0) / 260.0, 0.0, 1.0)[:, :, None]
    g_left = np.exp(-(((xx - w * 0.24) / (w * 0.34)) ** 2 + ((yy - h * 0.65) / (h * 0.20)) ** 2))[:, :, None]
    g_right = np.exp(-(((xx - w * 0.78) / (w * 0.34)) ** 2 + ((yy - h * 0.64) / (h * 0.20)) ** 2))[:, :, None]
    g_floor = np.exp(-(((xx - w * 0.50) / (w * 0.46)) ** 2 + ((yy - h * 0.84) / (h * 0.09)) ** 2))[:, :, None]
    arr += gate * g_left * np.array(left_rgb, dtype=np.float32) * 0.34
    arr += gate * g_right * np.array(right_rgb, dtype=np.float32) * 0.36
    arr += gate * g_floor * np.array([22.0, 34.0, 52.0], dtype=np.float32) * 0.55
    rng = np.random.default_rng(20261231)
    arr += rng.normal(0.0, 1.1, size=arr.shape).astype(np.float32)
    return np.clip(arr, 0, 255).astype(np.uint8)


def _add_floor_grid(d: ImageDraw.ImageDraw, w: int, h: int, y0: int = 1980, tint=(28, 64, 88)):
    for k in range(11):
        y = int(y0 + (h - y0) * (k / 10.0) ** 1.35)
        d.line([(60, y), (w - 60, y)], fill=tint, width=2)
    cx = w // 2
    for m in range(-7, 8):
        x_top = cx + m * 86
        x_bot = cx + m * 215
        d.line([(x_top, y0), (x_bot, h)], fill=tint, width=2)


def _iso_box(d: ImageDraw.ImageDraw, x: float, y: float, bw: float, bh: float, dx: float, dy: float,
             front, top, side, edge=None, ew: int = 3):
    p_front = [(x, y), (x + bw, y), (x + bw, y + bh), (x, y + bh)]
    p_top = [(x, y), (x + dx, y + dy), (x + bw + dx, y + dy), (x + bw, y)]
    p_side = [(x + bw, y), (x + bw + dx, y + dy), (x + bw + dx, y + bh + dy), (x + bw, y + bh)]
    d.polygon(p_top, fill=top, outline=edge)
    d.polygon(p_side, fill=side, outline=edge)
    d.polygon(p_front, fill=front, outline=edge)
    if edge:
        d.line([p_front[0], p_front[1], p_front[2], p_front[3], p_front[0]], fill=edge, width=ew)


def build_seed(ep: str) -> Image.Image:
    w, h = 1440, 2560
    base = _studio_canvas(w, h)
    im = Image.fromarray(base, mode='RGB')
    d = ImageDraw.Draw(im)
    _add_floor_grid(d, w, h, y0=2020, tint=(24, 52, 74))

    if ep == '1':
        # Open 8-GPU liquid-cooled server sled + 4 heavy CNC milled copper busbars
        _iso_box(d, 170, 1540, 960, 390, 130, -110,
                 front=(18, 25, 36), top=(28, 39, 56), side=(13, 18, 27), edge=(64, 155, 195), ew=4)
        # 8 GPU cold-plate modules inside tray
        for idx in range(8):
            gx = 215 + idx * 112
            gy = 1585
            _iso_box(d, gx, gy, 92, 235, 36, -32,
                     front=(25, 35, 48), top=(44, 64, 86), side=(18, 26, 38), edge=(32, 218, 255), ew=3)
            # Cyan micro-coolant channels
            for r in range(5):
                ry = gy + 32 + r * 38
                d.line([(gx + 14, ry), (gx + 78, ry)], fill=(26, 232, 255), width=5)
        # Cyan liquid manifold bar across top of GPUs
        _iso_box(d, 195, 1505, 925, 38, 45, -36,
                 front=(14, 135, 175), top=(55, 235, 255), side=(10, 95, 130), edge=(165, 250, 255), ew=3)
        # 4 thick molten/brushed copper HVDC busbars feeding front-left to center
        for b in range(4):
            bx = 120 + b * 145
            by = 1815 + b * 24
            _iso_box(d, bx, by, 540, 48, 95, -78,
                     front=(198, 96, 34), top=(255, 166, 78), side=(138, 60, 18), edge=(255, 214, 145), ew=4)
            # Steel bolts on busbar lugs
            for k in range(3):
                cx = bx + 95 + k * 165
                cy = by + 22
                d.ellipse((cx - 13, cy - 13, cx + 13, cy + 13), fill=(230, 236, 245), outline=(90, 42, 14), width=3)

    elif ep == '2':
        # Optical bench platform
        _iso_box(d, 110, 1790, 1100, 250, 110, -95,
                 front=(15, 20, 30), top=(24, 33, 48), side=(10, 14, 22), edge=(55, 95, 130), ew=3)
        # Left hero: 2.5D Silicon Interposer + Custom ASIC die + 8 HBM cubes
        _iso_box(d, 175, 1620, 470, 155, 75, -66,
                 front=(26, 52, 72), top=(38, 78, 106), side=(18, 38, 54), edge=(45, 228, 255), ew=4)
        # Central custom ASIC mirror die
        _iso_box(d, 315, 1545, 195, 105, 42, -36,
                 front=(16, 24, 38), top=(36, 210, 248), side=(14, 88, 122), edge=(190, 252, 255), ew=4)
        # 8 HBM stacks flanking the ASIC die (4 left, 4 right)
        for side_i, sx in enumerate((205, 535)):
            for m in range(4):
                hy = 1525 + m * 34
                _iso_box(d, sx, hy, 82, 26, 24, -20,
                         front=(46, 54, 68), top=(245, 196, 78), side=(140, 104, 32), edge=(255, 232, 150), ew=2)
        # High-speed glowing bus traces across optical bench
        for tr in range(7):
            ty = 1715 + tr * 14
            col = (34, 236, 255) if tr % 2 == 0 else (255, 186, 66)
            d.line([(650, ty), (815, ty)], fill=col, width=5)
        # Right hero: Heavy copper-finned GPU accelerator module
        _iso_box(d, 805, 1515, 415, 260, 78, -68,
                 front=(30, 34, 44), top=(52, 58, 72), side=(20, 24, 32), edge=(255, 154, 62), ew=4)
        for fin in range(14):
            fx = 835 + fin * 26
            d.line([(fx, 1535), (fx, 1755)], fill=(224, 122, 48), width=7)
        d.ellipse((960, 1585, 1090, 1715), fill=(18, 24, 34), outline=(255, 178, 78), width=6)

    elif ep == '3':
        # High-density dark server rack corridor + cyan transceivers + amber audit laser plane
        for side_idx, (rx, dx) in enumerate(((135, 95), (820, -95))):
            _iso_box(d, rx, 1290, 445, 760, 75, -62,
                     front=(16, 22, 32), top=(28, 38, 54), side=(12, 16, 24), edge=(46, 118, 156), ew=4)
            for blade in range(11):
                by = 1335 + blade * 64
                d.rectangle((rx + 28, by, rx + 416, by + 44), fill=(22, 30, 44), outline=(52, 82, 110), width=2)
                for port in range(8):
                    px = rx + 48 + port * 44
                    pcol = (28, 234, 255) if (blade + port) % 3 != 0 else (255, 166, 48)
                    d.rectangle((px, by + 13, px + 24, by + 30), fill=pcol)
        # Central armored cyan fiber bundle tray
        for fb in range(6):
            fx = 635 + fb * 28
            d.line([(fx, 1360), (fx + (fb - 2.5) * 36, 2180)], fill=(24, 214, 248), width=6)
        # Horizontal amber optical inspection laser beam sweeping across cabinets
        d.polygon([(70, 1690), (1370, 1650), (1390, 1735), (50, 1775)], fill=(255, 148, 38))
        d.line([(55, 1732), (1385, 1692)], fill=(255, 236, 175), width=9)

    elif ep == '4':
        # Precision steel vacuum chuck + 300mm rainbow-iridescent silicon wafer + DUV quartz projection lens
        d.ellipse((190, 1665, 1250, 2155), fill=(36, 44, 58), outline=(120, 145, 175), width=6)
        d.ellipse((235, 1625, 1205, 2085), fill=(18, 32, 48), outline=(72, 230, 255), width=6)
        # Rainbow iridescent micro-die grid across 300mm wafer
        cx, cy, rx_w, ry_w = 720, 1855, 455, 205
        palette = [(36, 228, 255), (68, 238, 178), (255, 206, 86), (118, 176, 255), (255, 148, 72)]
        for gx in range(-11, 12):
            for gy in range(-6, 7):
                px = cx + gx * 36
                py = cy + gy * 28
                norm = ((px - cx) / rx_w) ** 2 + ((py - cy) / ry_w) ** 2
                if norm <= 0.90:
                    col = palette[(gx + gy * 2) % len(palette)]
                    d.rectangle((px - 14, py - 10, px + 14, py + 10), fill=col, outline=(14, 22, 34), width=2)
        # Upper-middle DUV quartz optical projection lens barrel (strictly below y=1160)
        for ring_i, (ry, rw, col_o) in enumerate(((1180, 250, (185, 152, 82)), (1265, 290, (78, 212, 245)), (1360, 240, (220, 176, 88)))):
            d.ellipse((cx - rw, ry, cx + rw, ry + 125), fill=(26, 36, 52), outline=col_o, width=7)
        d.ellipse((cx - 175, 1415, cx + 175, 1515), fill=(42, 218, 255), outline=(215, 252, 255), width=5)
        # Subtle UV projection light boundaries onto wafer center
        d.line([(cx - 165, 1468), (cx - 310, 1835)], fill=(48, 232, 255), width=4)
        d.line([(cx + 165, 1468), (cx + 310, 1835)], fill=(48, 232, 255), width=4)

    elif ep == '5':
        # Left hero: Industrial titanium gas-turbine rotor wheel with 24 radial blades
        tcx, tcy = 420, 1735
        d.ellipse((tcx - 285, tcy - 285, tcx + 285, tcy + 285), fill=(22, 28, 38), outline=(255, 152, 48), width=8)
        for b in range(24):
            ang = b * (2.0 * math.pi / 24.0)
            ang2 = ang + 0.16
            x1, y1 = tcx + 95 * math.cos(ang), tcy + 95 * math.sin(ang)
            x2, y2 = tcx + 265 * math.cos(ang2), tcy + 265 * math.sin(ang2)
            bcol = (245, 162, 68) if b % 2 == 0 else (182, 198, 218)
            d.line([(x1, y1), (x2, y2)], fill=bcol, width=14)
        d.ellipse((tcx - 105, tcy - 105, tcx + 105, tcy + 105), fill=(44, 54, 70), outline=(255, 206, 118), width=7)
        # Heavy copper HVDC busbars + cyan power conduits bridging turbine to AI rack
        for k in range(3):
            by = 1685 + k * 46
            d.rectangle((665, by, 885, by + 24), fill=(235, 128, 44), outline=(255, 214, 140), width=3)
        d.line([(665, 1655), (885, 1655)], fill=(32, 236, 255), width=8)
        # Right hero: Liquid-cooled AI supercomputer cabinet
        _iso_box(d, 865, 1385, 410, 665, 72, -60,
                 front=(18, 26, 38), top=(30, 44, 62), side=(12, 18, 28), edge=(38, 228, 255), ew=5)
        for row in range(9):
            ry = 1435 + row * 66
            d.rectangle((898, ry, 1242, ry + 44), fill=(24, 36, 52), outline=(44, 152, 190), width=2)
            d.line([(916, ry + 22), (1222, ry + 22)], fill=(32, 238, 255), width=6)

    # Ensure top 42% stays clean dark studio negative space
    arr = np.array(im, dtype=np.float32)
    fade = np.clip((np.arange(h, dtype=np.float32) - 1010.0) / 180.0, 0.0, 1.0)[:, None, None]
    dark_top = np.array([4.0, 8.0, 17.0], dtype=np.float32)[None, None, :]
    arr = dark_top * (1.0 - fade) + arr * fade
    im_clean = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode='RGB')
    return im_clean.resize((720, 1280), Image.Resampling.LANCZOS)


def pick_sharpest_frame(frames: np.ndarray) -> tuple[int, Image.Image, float]:
    best_idx = len(frames) - 1
    best_score = -1e9
    for idx in range(min(8, len(frames) - 1), len(frames)):
        fr = frames[idx].astype(np.float32)
        gray = 0.299 * fr[:, :, 0] + 0.587 * fr[:, :, 1] + 0.114 * fr[:, :, 2]
        hero = gray[480:1180, 40:680]
        lap = (
            -4.0 * hero[1:-1, 1:-1]
            + hero[:-2, 1:-1]
            + hero[2:, 1:-1]
            + hero[1:-1, :-2]
            + hero[1:-1, 2:]
        )
        sharp = float(np.var(lap))
        top_leak = max(0.0, float(np.mean(gray[:420, :])) - 26.0) * 12.0
        score = sharp - top_leak
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx, Image.fromarray(frames[best_idx], mode='RGB'), round(best_score, 3)


def compose_cover(raw_frame: Image.Image, cfg: dict[str, str], pub_date: str) -> Image.Image:
    im = ImageOps.fit(raw_frame.convert('RGB'), (1080, 1920), Image.Resampling.LANCZOS)
    im = im.filter(ImageFilter.UnsharpMask(radius=1.3, percent=115, threshold=2))
    im = editor.shade(im, [
        (0, 70),
        (400, 60),
        (665, 142),
        (852, 0),
        (1410, 0),
        (1600, 100),
        (1775, 130),
        (1920, 120),
    ])
    g = ImageDraw.Draw(im)
    g.rounded_rectangle((340, 443, 740, 514), radius=10, fill='#ffcf50')
    date_label = f'{pub_date}   发布'
    disclaimer = 'AI 示意    /    云扬 AI 配音    /    AI 剪辑'
    editor.draw(im, 540, 474, date_label, 42, '#111922')
    editor.draw(im, 540, 580, cfg['line1'], 116, '#fafcff', 914, 4)
    editor.draw(im, 540, 722, cfg['line2'], 143, '#ffd04e', 920, 4)
    editor.draw(im, 540, 1430, cfg['anchor'], 45, '#fffffe', 882, 3)
    editor.draw(im, 540, 1512, disclaimer, 34, '#f8f8f7', 840, 2)
    return im


def run(*args: str) -> None:
    assert args, 'usage: wan_cover.py <1..5> [rev]'
    ep = str(args[0])
    assert ep in COVERS, f'Invalid episode: {ep}'
    rev = int(args[1]) if len(args) > 1 else 0
    cfg = COVERS[ep]

    art_dir = HERE / 'art'
    art_dir.mkdir(parents=True, exist_ok=True)
    seed_png = art_dir / (f'seed_{ep}.png' if rev == 0 else f'seed_{ep}_r{rev}.png')
    seed_im = build_seed(ep)
    seed_im.save(seed_png, compress_level=3)

    shot_title = f'ep{ep}_cover' if rev == 0 else f'ep{ep}_cover_r{rev}'
    shot_seed = 202612310 + int(ep) + 100 * rev
    gpu_dir = HERE / 'gpu-client' if (HERE / 'gpu-client/client.json').is_file() else ROOT / '.runtime/gpu-client'
    if (gpu_dir / 'client.json').is_file():
        mp4_path = client.render_shot(
            gpu_dir,
            image_path=seed_png,
            prompt=cfg['prompt'],
            project='ai5_1231_covers',
            title=shot_title,
            width=720,
            height=1280,
            frames=25,
            seed=shot_seed,
            fps=16,
            notify=lambda stage: print('wan_cover', ep, shot_title, stage, flush=True),
        )
        npy_path = mp4_path.parent / '原始画面.npy'
        frames = np.load(npy_path, mmap_mode='r', allow_pickle=False)
        best_idx, best_im, score = pick_sharpest_frame(frames)
    elif os.environ.get('ALLOW_LOCAL_SCIFI_COVER') == '1':
        import scifi_cover_3d
        scifi_png = art_dir / (f'scifi3d_{ep}.png' if rev == 0 else f'scifi3d_{ep}_r{rev}.png')
        scifi_cover_3d.render_scifi_base(str(ep), scifi_png)
        mp4_path = scifi_png
        best_idx = 0
        best_im = Image.open(scifi_png).convert('RGB').resize((1080, 1920), Image.Resampling.LANCZOS)
        arr_g = np.asarray(best_im.convert('L'), dtype=np.float32)
        score = float(np.mean(np.abs(np.diff(arr_g, axis=1))) + np.mean(np.abs(np.diff(arr_g, axis=0))))
    else:
        raise RuntimeError(f'未检测到70算力端连接配置 {gpu_dir}/client.json；请先挂载70算力端凭证，或显式设置 ALLOW_LOCAL_SCIFI_COVER=1 使用本地3D科幻微距渲染。')
    raw_save = art_dir / f'wan_raw_{ep}.png'
    best_im.save(raw_save, compress_level=3)

    pub_date = live_beijing_date()
    final_im = compose_cover(best_im, cfg, pub_date)

    proj_dir = HERE / 'works' / f'ai1231-{ep}'
    cinema_dir = proj_dir / 'cinema'
    cinema_dir.mkdir(parents=True, exist_ok=True)
    cover_png = cinema_dir / 'cover.png'
    final_im.save(cover_png, compress_level=3)

    date_label = f'{pub_date}   发布'
    (proj_dir / 'cinema/cover-date.json').write_text(
        json.dumps({'date': pub_date, 'label': date_label}, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
    )
    info_doc = {
        'episode': int(ep),
        'slug': f'ai1231-{ep}',
        'beijing_date': pub_date,
        'date_badge': date_label,
        'line1': cfg['line1'],
        'line2': cfg['line2'],
        'anchor': cfg['anchor'],
        'disclaimer': 'AI 示意    /    云扬 AI 配音    /    AI 剪辑',
        'wan_mp4': str(mp4_path),
        'wan_frame_index': best_idx,
        'sharpness_score': score,
        'cover_sha256': hashlib.sha256(cover_png.read_bytes()).hexdigest(),
    }
    (proj_dir / 'cinema/cover-meta.json').write_text(
        json.dumps(info_doc, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
    )
    print('wan_cover ready', f'ai1231-{ep}', pub_date, 'frame', best_idx, 'score', score, cover_png, flush=True)


if __name__ == '__main__':
    run(*sys.argv[1:])
