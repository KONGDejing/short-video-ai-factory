"""Read a single page of works from an existing creator session. No publishing APIs."""
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit


PROFILES = Path(__file__).resolve().parents[1] / ".runtime/creator-connectors"
PAGES = {
    "douyin": ("https://creator.douyin.com/creator-micro/content/manage",
               "article[class*=creator-work-card]", "https://www.douyin.com/video/"),
    "kuaishou": ("https://cp.kuaishou.com/article/manage/video",
                 ".video-item", "https://www.kuaishou.com/short-video/"),
}
ID_PATTERN = {"douyin": r"\d{18,20}", "kuaishou": r"[a-zA-Z0-9_-]{6,38}"}
# Only platform labels from this vocabulary may leave the probe.
LABELS = {
    "rejected": ("审核不通过", "审核未通过", "审核失败", "未通过审核", "未通过",
                 "作品违规", "已被禁止播放", "已下架", "已删除", "已屏蔽"),
    "limited": ("不适宜公开", "限制自己可见", "仅自己可见", "仅好友可见", "仅粉丝可见", "私密",
                "不推荐", "相似作品", "流量减少", "推荐受限", "限制推荐", "减少推荐",
                "不适宜推荐", "限制曝光", "部分可见", "好友可见", "涉及版权", "版权问题",
                "侵权", "涉嫌侵权", "疑似侵权", "疑似搬运", "高度相似", "与他人作品高度相似",
                "与他人作品相似", "作品高度相似", "高度重复", "疑似抄袭", "涉及版权问题", "暂不适宜推荐"),
    "reviewing": ("审核中", "审核中，请耐心等待", "待审核", "复审中", "作品审核中"),
    "processing": ("处理中", "转码中", "上传中", "发布中", "作品处理中"),
    "published": ("已发布", "已公开", "公开发布", "发布成功"),
}
SAFE = frozenset(label for labels in LABELS.values() for label in labels)


def _blank():
    return dict(status="unknown", id="", label="", url="", identity_ok=False)


def _title(text, target):
    title = target["title"].strip()
    # The Kuaishou text field usually starts with the title, then the caption.
    return any(line == title or line.startswith((title + " ", title + "#", title + "＃"))
               or (target.get("date") and line.startswith(title + target["date"]))
               for line in map(str.strip, text.splitlines()))


def _link_id(site, url):
    if not isinstance(url, str):
        return ""
    try:
        u = urlsplit(url)
    except ValueError:
        return ""
    hosts, prefix = ((("www.douyin.com", "www.iesdouyin.com"), r"/(?:share/)?video/")
                     if site == "douyin" else
                     (("www.kuaishou.com",), r"/(?:short-video|photo|fw/photo)/"))
    if u.scheme not in ("https", "http") or u.hostname not in hosts:
        return ""
    match = re.fullmatch(prefix + "(" + ID_PATTERN[site] + ")/?", u.path)
    return match.group(1) if match else ""


def _records(site, obj, wanted):
    """Never join the ID in one object to the title/label in another."""
    if isinstance(obj, list):
        for child in obj:
            yield from _records(site, child, wanted)
    if not isinstance(obj, dict):
        return
    fields = (("aweme_id", "awemeId") if site == "douyin"
              else ("photoId", "photoID", "photo_id", "photoIdStr", "photoIdStrV2", "encryptedPhotoId"))
    ids = {str(obj[f]) for f in fields if f in obj
           and re.fullmatch(ID_PATTERN[site], str(obj[f]))}
    share = obj.get("share_info")
    for src in (obj, share if isinstance(share, dict) else {}):
        for f in ("share_url", "shareUrl"):
            ids.add(_link_id(site, src.get(f)))
    ids.discard("")
    if not ids and site == "douyin":
        ids = {str(obj[f]) for f in ("item_id", "itemId") if f in obj
               and re.fullmatch(ID_PATTERN[site], str(obj[f]))}
    if len(ids) == 1 and (wanted is None or ids & wanted):
        titles = [obj[k] for k in ("title", "item_title", "itemTitle", "desc", "caption",
                                    "photoCaption", "photoTitle", "share_title") if isinstance(obj.get(k), str)]
        status = obj.get("status")
        meta = status if isinstance(status, dict) else {}
        labels = {v for src in (obj, meta) for k, v in src.items()
                  if re.search("status|audit|review|state|publish|permission|violation|warn|reason", k, re.I)
                  and isinstance(v, str) and v in SAFE}
        # Three values: risk, complete clean flags, or insufficient flags.
        flags = ("is_delete", "is_prohibited", "is_private", "private_status")
        veto = None
        if any(src.get(k) for src in (obj, meta) for k in (*flags, "isPrivate")):
            veto = True
        elif any(all(type(src.get(k)) in (int, bool) and src[k] == 0 for k in flags)
                 for src in (obj, meta)):
            veto = False
        if titles:
            yield (ids.pop(), titles, labels, veto)
    for child in obj.values():
        if isinstance(child, (list, dict)):
            yield from _records(site, child, wanted)


def _compact(text):
    return re.sub(r"[\s\u200b\ufeff]+", "", text).replace("＃", "#")


def _same_copy(card, target, titles):
    """Require the entire dated description in the same object and card."""
    date = target.get("date") or ""
    if not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", date):
        return False
    title = _compact(target["title"])
    lines = [_compact(s) for s in card["text"].splitlines()]
    for raw in titles:
        desc = _compact(raw).removeprefix(title)
        if not desc.startswith(date) or len(desc) < len(date) + 4:
            continue
        expected = title + desc
        for start, line in enumerate(lines):
            if not line.startswith(title):
                continue
            visible = ""
            for piece in lines[start:]:
                visible += piece
                if visible == expected:
                    return True
                if not expected.startswith(visible):
                    break
    return False


def _other_work(site, refs, work_id):
    for ref in refs:
        uid = ref if re.fullmatch(ID_PATTERN[site], ref) else _link_id(site, ref)
        if uid and uid != work_id:
            return True
    return False


def _resolve(site, target, cards, records):
    result = _blank()
    work_id = target["id"]
    bound = []
    candidates = [c for c in cards if _title(c["text"], target)]
    for card in candidates:
        # Only inspect attributes, never search arbitrary caption text for IDs.
        if any(re.search(r"(?<![A-Za-z0-9_-])" + re.escape(work_id) + r"(?![A-Za-z0-9_-])",
                         unquote(value)) for value in card["refs"]):
            bound.append(card)
    if len(bound) > 1:
        return result
    matching = [r for r in records if any(_title(s, target) for s in r[1])]
    own = [r for r in matching if r[0] == work_id]
    if not bound and not own:
        return result
    # The Douyin UI may omit work IDs. Never transfer labels between namesakes,
    # even when only one of their IDs is monitored.
    full = []
    if (site == "douyin" and len(candidates) == 1 and {r[0] for r in matching} == {work_id}
            and not _other_work(site, candidates[0]["refs"], work_id)):
        full = [r for r in own if _same_copy(candidates[0], target, r[1])]
        if full:
            bound = candidates
    labels = {s for r in own for s in r[2] if s in SAFE}
    veto = any(r[3] is True for r in own)
    if bound:
        excluded = {target["title"].strip()}
        excluded.update(line.strip() for r in own for text in r[1] for line in text.splitlines())
        labels.update(v.strip() for v in bound[0]["labels"]
                      if v.strip() in SAFE and v.strip() not in excluded)
    result.update(identity_ok=True, id=work_id, url=PAGES[site][2] + work_id)
    for status, words in LABELS.items():
        if status == "published" and veto:
            break
        for label in words:
            if label in labels:
                result.update(status=status, label=label)
                return result
    if not labels and not veto and any(r[3] is False for r in full):
        result["clear"] = True
    return result


_CARDS = r"""cards => cards.slice(0, 20).map(card => {
    const visible = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
    const elements = [card, ...card.querySelectorAll('*')];
    const values = elements.flatMap(el => [...el.attributes].filter(a =>
        /^(?:href|src|id|data-(?:[\w-]*-)?(?:id|key|awemeid|itemid|photoid))$/i.test(a.name)
    ).map(a=>a.value));
    const text = card.innerText || '';
    return {text, refs: values, labels: text.split('\n').concat(elements.filter(e =>
        /status|state|audit|review|badge|tag|limit|permission/i.test(e.getAttribute('class') || '')
        && visible(e)).map(e => e.innerText || ''))};
})"""


def _collect(site, wanted):
    from playwright.sync_api import sync_playwright

    url, selector, _ = PAGES[site]
    host = urlsplit(url).hostname
    port = int((PROFILES / site / "profile/DevToolsActivePort").read_text().splitlines()[0])
    records = []

    def response(r):
        u = urlsplit(r.url)
        if (u.scheme != "https" or u.hostname != host or r.request.resource_type not in ("xhr", "fetch")
                or "json" not in r.headers.get("content-type", "").lower()):
            return
        try:
            # Other IDs are needed only in memory to rule out duplicate titles.
            records.extend(_records(site, r.json(), None if site == "douyin" else wanted))
        except Exception:
            # Some portal requests expire while rendering. DOM evidence remains usable.
            return

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=9000)
        page = browser.contexts[0].new_page()
        try:
            page.on("response", response)
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            cards = page.locator(selector)
            cards.first.wait_for(state="visible", timeout=17000)
            page.wait_for_timeout(1700)
            if urlsplit(page.url)._replace(query="", fragment="").geturl().rstrip("/") != url:
                return [], []
            return cards.evaluate_all(_CARDS), records
        finally:
            page.close()


def observe(site, targets):
    """Inspect up to 20 recent works. A missing review badge never implies publication."""
    if site not in PAGES:
        raise ValueError("仅支持抖音和快手")
    targets = list(targets)
    if len(targets) > 20 or len({t["key"] for t in targets}) != len(targets):
        raise ValueError("每次至多检查20条，作品键不可重复")
    result = {t["key"]: _blank() for t in targets}
    valid = [t for t in targets if isinstance(t.get("id"), str)
             and re.fullmatch(ID_PATTERN[site], t["id"]) and (t.get("title") or "").strip()]
    if not valid:
        return result
    try:
        cards, records = _collect(site, {t["id"] for t in valid})
    except Exception:
        # A disconnected browser or expired login is never evidence of rejection.
        return result
    for t in valid:
        result[t["key"]] = _resolve(site, t, cards, records)
    return result
