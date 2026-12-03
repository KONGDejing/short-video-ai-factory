"""Check decoded source pixels separately from the exported canvas size.

Dimensions cannot prove capture provenance or perceptual sharpness. A visual
review is still needed for blur, prior upscaling and compression artefacts.
"""
import math

MIN_SOURCE_SHORT_EDGE = 1080


def require_source_resolution(info, label="视频素材"):
    streams = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    stream = streams[0] if streams else {}
    width, height = stream.get("width", 0), stream.get("height", 0)
    if (type(width) is not int or type(height) is not int
            or min(width, height) < MIN_SOURCE_SHORT_EDGE):
        raise ValueError(f"原片清晰度不足：{label} 实测 {width}×{height}；"
                         "请补充短边至少1080像素的原片，放大输出不能替代高清源")
    return {"version": 1, "width": width, "height": height,
            "minimum_short_edge": MIN_SOURCE_SHORT_EDGE, "passed": True,
            "scope": "decoded_source_dimensions_only; not_proof_of_native_capture_or_sharpness"}


def require_pixel_fit(source, region, box_width, box_height):
    """Reject enlarging the visible subject; decorative backgrounds are exempt."""
    width, height = source["width"], source["height"]
    if region:
        rect = region.get("rect", [])
        if len(rect) != 4 or any(type(n) not in (int, float) or not math.isfinite(n) for n in rect):
            raise ValueError("裁切区域必须为有效的归一化坐标")
        x, y, w, h = rect
        if min(x, y) < 0 or min(w, h) <= 0 or x + w > 1 or y + h > 1:
            raise ValueError("裁切区域超出原片")
        width, height = width * w, height * h
    scale = min(box_width / width, box_height / height)
    if scale > 1.001:
        raise ValueError(f"镜头会将有效原片像素放大 {scale:.2f} 倍；请减少裁切、保留全景或更换更高清的原片")
