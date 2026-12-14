"""Bind a separately designed cover to its original without freezing the video."""
from pathlib import Path

STYLE = 'cinematic-blue-amber-v1'
DESIGN_INSTRUCTION = '''抖音不另传封面图。第一帧的动态画面就要有完整、清晰、居中的大标题，禁止标题淡入或延迟出现。须解码第0帧验收，发布表单仍填写作品标题。仅快手为每条作品单独设计一张高冲击力科技海报，使用本条不同的主体、构图与环境，不复用整张旧海报；统一深蓝底、青色科技光、暖橙轮廓光，白色第一行＋黄色第二行粗黑描边大标题。两行各4–7字，短句准确，不堆满长文、不伪造排名或性能。标题居中放中上部，主体轮廓清楚，缩到150像素仍能看清。生成式插画标注“AI设计封面”，不得冒充装备实拍。参考封面的视觉层级，不复制对标账号的署名与作品。使用可用图像大模型为每期创作，按docs/cover-design-standard.md验收并把成图绑定到media.editorial_cover；缺少生成能力时如实说明，不影响抖音交付。发布封面独立于首镜头：成片仍直接播放真实动态画面，不插静止或静音海报。口播字幕水平居中于画面中线，1080 宽时中心为 540，长句按停顿分行，两侧对称留白。快手必须经官方“上传封面→确认”，再核对选中图与定稿一致。'''


def approved_editorial_cover(media, item_id):
    """Optional for historical items; supplied assets fail closed on mismatch."""
    record = media.get('editorial_cover')
    if not record:
        return None
    from PIL import Image
    from services.factory_branding import file_sha256
    root = Path(__file__).resolve().parents[1] / 'storage/factory'
    path = Path(record.get('path', '')).resolve()
    if (not path.is_relative_to(root.resolve()) or not path.is_file()
            or record.get('item_id') != item_id or record.get('style') != STYLE
            or record.get('reviewed') is not True
            or file_sha256(path) != record.get('sha256')):
        raise ValueError('独立封面没有绑定本条作品或未通过定稿核验')
    lines = record.get('headline_lines')
    if (not isinstance(lines, list) or len(lines) != 2
            or any(not isinstance(line, str) or not line.isprintable() or len(line.strip()) < 2
                   or sum(1 if ch.isascii() else 2 for ch in line) > 20 for line in lines)):
        raise ValueError('独立封面必须使用两行清晰短标题')
    with Image.open(path) as image:
        width, height = image.size
        if width < 1000 or height < 1300 or abs(width / height - .75) > .02:
            raise ValueError('独立封面需要高清3:4画幅')
        image.verify()
    return path, {'kind': 'original_ai_poster', 'style': STYLE, 'version': 1,
                  'text_rendered': '\n'.join(lines), 'sha256': record['sha256'],
                  'title_alignment': 'center', 'title_position': 'upper_middle',
                  'ai_disclosure': 'AI设计封面'}
