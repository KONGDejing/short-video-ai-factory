"""A replacement on one platform must not invalidate another platform's receipt."""


def submission_revision(media, platform):
    media = media or {}
    value = (media.get('platform_submission_revisions') or {}).get(
        platform, media.get('submission_revision', 0))
    if type(value) is not int or not 0 <= value <= 100:
        raise ValueError('无效的平台重发版本')
    return value
