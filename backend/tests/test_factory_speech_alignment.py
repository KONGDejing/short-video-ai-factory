import pytest

from services.factory_speech_alignment import original_text_cues
from services.factory_media import _match_text


def words(text):
    return [{'text':c,'start':i*.2,'end':(i+1)*.2} for i,c in enumerate(text)]


def test_alignment_preserves_original_spelling_and_puts_scene_start_at_actual_speech():
    script='AI先看真实动作。再看任务完成情况。'
    heard=_match_text(script)
    anchors=['AI先看真实动作。','再看任务完成情况。']
    cues,quality=original_text_cues(script,words(heard),len(heard)*.2,scene_anchors=anchors)
    assert ''.join(c['text'] for c in cues)==script
    assert quality['readback_similarity']==1 and quality['interpolated_characters']==0
    second=next(c for c in cues if c['text'].startswith('再看'))
    assert second['start']==pytest.approx(len(_match_text(anchors[0]))*.2)
    assert 'AI' in cues[0]['text']


def test_minor_recognition_error_is_disclosed_and_does_not_rewrite_the_approved_text():
    script='先看真实动作，再看任务完成情况。'
    heard=_match_text(script).replace('务','物')
    cues,quality=original_text_cues(script,words(heard),len(heard)*.2)
    assert ''.join(c['text'] for c in cues)==script
    assert quality['interpolated_characters']==1
    assert all(c['end']>c['start'] for c in cues)


@pytest.mark.parametrize('script,heard', [
    ('先看真实动作。再看任务完成情况。', '先看真實動作再看任務完成情況'),
    ('先看真實動作。再看任務完成情況。', '先看真实动作再看任务完成情况'),
])
def test_chinese_script_variants_keep_approved_text_and_actual_scene_timing(script, heard):
    first, second = [part + '。' for part in script.split('。')[:2]]
    cues, quality = original_text_cues(script, words(heard), len(heard)*.2,
                                     scene_anchors=[first, second])
    assert ''.join(c['text'] for c in cues) == script
    assert quality['recognized_text'] == heard
    assert quality['readback_similarity'] == 1
    assert quality['interpolated_characters'] == 0
    assert cues[1]['start'] == pytest.approx(len(_match_text(first))*.2)


def test_orthography_conversion_does_not_hide_missing_speech():
    with pytest.raises(ValueError, match='匹配不足'):
        original_text_cues('机械臂接住飞船。人员继续检查任务完成情况。',
                           words('機械臂接住飛船'), 3)


def test_wrong_audio_or_an_unknown_scene_anchor_cannot_be_used_for_alignment():
    with pytest.raises(ValueError,match='匹配不足'):
        original_text_cues('先看真实动作。',words('完全不相干的说话内容'),3)
    with pytest.raises(ValueError,match='锚点不在原稿'):
        original_text_cues('先看真实动作。',words('先看真实动作'),3,scene_anchors=['凭空新增的台词。'])


def test_high_similarity_does_not_allow_an_unplanned_repeated_phrase():
    script = ('航展进入最后准备阶段，陆军直升机已经陆续抵达现场。'
              '本届航展也不只有军用飞机。民用航空同样有值得关注的新展示。'
              '我们将继续跟进公开的筹备进展，区分已完成的测试和未来计划。'
              '不同飞机承担不同任务，介绍以官方披露的信息为准。')
    heard = _match_text(script).replace('本届航展也不只有军用飞机',
                                      '本届航展也不只有军用飞机本届航展也不只有军用飞机')
    with pytest.raises(ValueError, match='疑似重复口播'):
        original_text_cues(script, words(heard), len(heard)*.2)


def test_repetition_already_in_the_approved_script_is_preserved():
    script = '先看真实动作，再看实际结果。镜头切换之后，先看真实动作，再看实际结果。'
    heard = _match_text(script)
    cues, quality = original_text_cues(script, words(heard), len(heard)*.2)
    assert ''.join(c['text'] for c in cues) == script
    assert quality['readback_similarity'] == 1


def test_small_nonrepeating_asr_insertion_stays_disclosed():
    script = ('航展进入最后准备阶段，陆军直升机已经陆续抵达现场。'
              '民用航空同样有值得关注的新展示。我们将继续跟进公开的筹备进展，'
              '区分已完成的测试和未来计划。不同飞机承担不同任务。')
    heard = _match_text(script).replace('民用航空', '另外我们再看看民用航空')
    cues, quality = original_text_cues(script, words(heard), len(heard)*.2)
    assert ''.join(c['text'] for c in cues) == script
    assert quality['readback_similarity'] < 1


def test_rejected_audio_keeps_word_timestamps_for_review(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from services import factory_speech_alignment as alignment
    from services import factory_resources

    script = '先看真实动作。' * 20 + '接下来查看完整测试结果。'
    heard = _match_text(script) + '接下来查看完整测试结果'
    samples = words(heard)
    segment = SimpleNamespace(words=[SimpleNamespace(word=w['text'], start=w['start'], end=w['end'])
                                     for w in samples])
    model = SimpleNamespace(transcribe=lambda *args, **kwargs: (iter([segment]), None))
    monkeypatch.setattr(alignment, '_duration', lambda path: len(heard)*.2)
    monkeypatch.setattr(factory_resources, 'ensure_memory_available', lambda: None)
    with pytest.raises(ValueError, match='疑似重复口播'):
        alignment.align_audio(script, 'unused.mp3', tmp_path, model=model)
    assert json.loads((tmp_path/'asr-words.json').read_text()) == samples
    assert not (tmp_path/'aligned-subtitles.ass').exists()
