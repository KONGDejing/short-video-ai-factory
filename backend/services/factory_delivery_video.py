"""Finish an uploadable MP4 with its lettered opening, preserving voice timing."""
from pathlib import Path
import os

from services.factory_media import _probe, _run
from services.factory_resources import ensure_memory_available


def verify_opening_title(video, title_overlay, preview):
    """Check actual frame zero against opaque headline pixels, including the outline."""
    from PIL import Image
    import numpy as np
    from services.factory_branding import file_sha256

    # Never seek to a later, more flattering frame for this check.
    _run(['ffmpeg', '-y', '-v', 'error', '-threads', '2', '-i', str(video),
          '-map', '0:v:0', '-frames:v', '1', str(preview)])
    with Image.open(preview) as frame, Image.open(title_overlay) as overlay:
        if frame.size != overlay.size or overlay.mode != 'RGBA':
            raise ValueError('抖音首帧与标题层尺寸或格式不一致')
        actual = np.asarray(frame.convert('RGB'), dtype=np.int16)
        expected = np.asarray(overlay, dtype=np.int16)
    opaque = expected[:, :, 3] >= 235
    ink = opaque & (expected[:, :, :3].max(axis=2) >= 185)
    outline = opaque & (expected[:, :, :3].max(axis=2) < 80)
    if ink.mean() < .001 or outline.mean() < .0005:
        raise ValueError('缺少清晰的首帧大标题及描边')
    ys, xs = np.where(ink)
    h, w = ink.shape
    if ys.max() > .40*h or abs((xs.min()+xs.max())/2 - w/2) > .08*w:
        raise ValueError('首帧标题应在画面中上部居中显示')
    if w > h:
        # Check the actual silhouette, including the outline. The 3:4 list
        # thumbnail crops the sides of landscape video even when centered.
        left = (w - 3 * h / 4) / 2
        columns = np.flatnonzero((ink | outline).any(axis=0))
        if columns[0] < left or columns[-1] >= w - left:
            raise ValueError('横屏首帧标题超出抖音 3:4 居中缩略图，请缩短标题或缩小字号')
    delta = np.abs(actual - expected[:, :, :3]).mean(axis=2)
    # Test each line separately so a missing second line cannot pass.
    rows = np.unique(ys)
    lines = np.split(rows, np.where(np.diff(rows) > max(2, round(.006*h)))[0]+1)
    for line in lines:
        if (delta[line][ink[line]] < 58).mean() < .85:
            raise ValueError('实际第 0 帧缺少完整大标题，禁止延迟出现或淡入')
    if (delta[outline] < 58).mean() < .8:
        raise ValueError('首帧标题描边与定稿不一致')
    return {'frame': 0, 'passed': True, 'method': 'decoded_title_pixels_v1',
            'video_sha256': file_sha256(video), 'preview_sha256': file_sha256(preview)}


def require_douyin_title(variant):
    quality = variant.get('delivery_quality') or {}
    check = quality.get('opening_title') or {}
    if not str(variant.get('title') or '').strip():
        raise ValueError('抖音作品标题不能为空')
    if (check.get('method') != 'decoded_title_pixels_v1' or check.get('frame') != 0
            or check.get('passed') is not True or not check.get('video_sha256')
            or check.get('video_sha256') != quality.get('delivery_sha256')):
        raise ValueError('抖音成片缺少第 0 帧大标题核验，请先重新导出')


def render_delivery_video(source, cover, target, *, opening_mode="brand_card", title_overlay=None,
                          persistent_title=False, branding=None, attribution_y=700, caption_safe_area_version=0,
                          verify_title=False):
    ensure_memory_available()
    source, cover, target = Path(source), Path(cover), Path(target)
    info = _probe(source)
    video = next(s for s in info['streams'] if s['codec_type'] == 'video')
    if not any(s['codec_type'] == 'audio' for s in info['streams']):
        raise ValueError('完整成片必须包含口播音轨')
    duration = float(info['format']['duration'])
    # The opening appears while the existing hook is spoken. No silence is
    # prepended and all narration/subtitle timestamps remain unchanged.
    if opening_mode not in {"brand_card", "first_frame_title"}:
        raise ValueError("未知视频开场模式")
    if verify_title and opening_mode != "first_frame_title":
        raise ValueError('抖音开场必须使用带标题的动态视频')
    if opening_mode == "first_frame_title" and not title_overlay:
        raise ValueError("真实首帧开场必须提供透明标题层")
    opening_seconds = min(2.4 if opening_mode == "first_frame_title" else 0.9, duration / 2)
    if persistent_title and opening_mode != 'first_frame_title':
        raise ValueError('常驻标题必须叠加在真实视频上')
    title_seconds = duration if persistent_title else opening_seconds
    layer = Path(title_overlay) if opening_mode == "first_frame_title" else cover
    if opening_mode == "first_frame_title":
        from PIL import Image
        with Image.open(layer) as image:
            if image.mode != "RGBA" or image.getchannel("A").getextrema()[0] != 0:
                raise ValueError("首帧标题层必须保留透明区域，不能替换真实画面")
    width, height = video['width'], video['height']
    temp = target.with_name(target.stem + '.tmp.mp4')
    brand_quality = {}
    graph = f'[1:v]scale={width}:{height},setsar=1[c];[0:v][c]overlay=enable=\'lt(t,{title_seconds})\':shortest=1'
    if branding:
        from services.factory_branding import write_branding_subtitle
        signature = target.with_suffix('.branding.ass')
        brand_quality = write_branding_subtitle(branding, duration, signature, position_y=attribution_y)
        escaped = str(signature.resolve()).replace('\\', '\\\\').replace(':', '\\:').replace("'", "'\\''")
        graph += f"[lettered];[lettered]ass=filename='{escaped}'[v]"
    else:
        graph += '[v]'
    try:
        _run(['ffmpeg', '-y', '-v', 'error', '-threads', '2', '-i', str(source),
              '-loop', '1', '-framerate', '24', '-i', str(layer), '-filter_complex_threads', '1',
              '-filter_complex', graph,
              '-map', '[v]', '-map', '0:a:0', '-t', str(duration), '-c:v', 'libx264', '-preset', 'veryfast',
              '-crf', '20', '-pix_fmt', 'yuv420p', '-threads', '2', '-c:a', 'copy', '-movflags', '+faststart', str(temp)], timeout=1200)
        output = _probe(temp)
        if abs(float(output['format']['duration']) - duration) > .2:
            raise ValueError('完整成片时长发生异常变化')
        def audio_hash(path):
            return _run(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:a:0', '-c:a', 'copy',
                         '-f', 'hash', '-hash', 'sha256', '-']).stdout.strip()
        if audio_hash(source) != audio_hash(temp):
            raise ValueError('完整成片音轨与已审核口播不一致')
        if verify_title:
            brand_quality['opening_title'] = verify_opening_title(temp, layer, cover)
        elif opening_mode == "first_frame_title":
            # The downloadable poster is the decoded first frame of this MP4.
            _run(['ffmpeg', '-y', '-v', 'error', '-i', str(temp), '-frames:v', '1', str(cover)])
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    from services.factory_branding import file_sha256
    return {**brand_quality, 'delivery_sha256': file_sha256(target),
            'cover_integrated': True, 'opening_mode': opening_mode,
            'source_motion_preserved': opening_mode == 'first_frame_title',
            'persistent_title': persistent_title, 'title_seconds': title_seconds,
            'caption_safe_area_version': caption_safe_area_version,
            'opening_seconds': opening_seconds, 'audio_preserved': True,
            'duration': float(output['format']['duration'])}
