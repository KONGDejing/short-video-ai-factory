"""An approved poster cannot silently cross originals or change after review."""
from PIL import Image
import pytest
from services import factory_cover_art as cover
from services.factory_branding import file_sha256


def test_poster_binding_dimensions_and_file_integrity(tmp_path, monkeypatch):
    monkeypatch.setattr(cover, '__file__', str(tmp_path/'backend/services/factory_cover_art.py'))
    path = tmp_path/'backend/storage/factory/cover.jpg'
    path.parent.mkdir(parents=True)
    Image.new('RGB',(1080,1440),'blue').save(path)
    record = {'path':str(path),'item_id':'one','sha256':file_sha256(path),
              'style':cover.STYLE,'headline_lines':['防空王牌','不止导弹'],'reviewed':True}
    assert cover.approved_editorial_cover({'editorial_cover':record},'one')[0] == path
    record['headline_lines'] = ['GPT-6.3 Astra', '纯代码造星球']
    assert cover.approved_editorial_cover({'editorial_cover':record},'one')[0] == path
    for line in ['超' * 11, 'a' * 21, '额外\n一行', '  ']:
        with pytest.raises(ValueError, match='两行清晰短标题'):
            cover.approved_editorial_cover({'editorial_cover':{**record,'headline_lines':[line,'第二行']}},'one')
    with pytest.raises(ValueError,match='本条作品'):
        cover.approved_editorial_cover({'editorial_cover':record},'two')
    Image.new('RGB',(1080,1440),'red').save(path)
    with pytest.raises(ValueError,match='定稿核验'):
        cover.approved_editorial_cover({'editorial_cover':record},'one')
    record['sha256'] = file_sha256(path)
    record['reviewed'] = False
    with pytest.raises(ValueError,match='定稿核验'):
        cover.approved_editorial_cover({'editorial_cover':record},'one')
    assert cover.approved_editorial_cover({},'historical-item') is None
