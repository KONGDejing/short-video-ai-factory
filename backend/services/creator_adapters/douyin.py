"""Observed Douyin creator login UI; upload/publish require later live testing."""
from collections import deque
import json
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error as BrowserError, TimeoutError as BrowserTimeout, expect

from .base import BaseAdapter, clean_url
from .submission import SubmissionWatch
from services.creator_login_status import douyin_verification
from services.factory_douyin_topics import BOARD_URL, board_snapshot, match_topic

HOME_URL = "https://creator.douyin.com/"
# The portal's document/resource transfer stalled with the older browser's HTTP2
# stack in this environment. These standard network flags do not alter auth UI.
BROWSER_ARGS = ["--disable-http2", "--disable-quic"]
HOT_CARD = '[class^="each-card-"]'
HOT_TITLE = '[class^="video-base-title-text-"]'
HOT_UPLOAD = '/creator-micro/content/publish'


class Adapter(SubmissionWatch, BaseAdapter):
    supports_prepare = True
    supports_publish = True
    portal_host = "creator.douyin.com"

    def __init__(self, context):
        super().__init__(context)
        self._network, self._errors = deque(maxlen=100), deque(maxlen=20)
        self.page.on("response", lambda response: self._network.append({
            "host": urlsplit(response.url).hostname, "status": response.status,
            "type": response.request.resource_type}))
        self.page.on("requestfailed", lambda request: self._network.append({
            "host": urlsplit(request.url).hostname, "error": request.failure,
            "type": request.resource_type}))
        self.page.on("pageerror", lambda error: self._errors.append(type(error).__name__))

    def _qr_panel(self):
        # Both the landing card and modal may exist; prefer the visible modal.
        return self.visible([
            self.page.locator(".douyin-creator-master-modal-content .ZKVC3H8u"),
            self.page.locator("[class*=douyin-login-container] .ZKVC3H8u"),
        ])

    def _qr_ready(self, panel):
        if panel is None:
            return False
        for image in panel.locator(".YJz68tAT img, .YJz68tAT canvas, .YJz68tAT svg").all():
            if not image.is_visible():
                continue
            box = image.bounding_box(timeout=1500)
            if not box or min(box["width"], box["height"]) < 100:
                continue
            # A logo inside an empty QR box is not a scannable login code.
            if image.evaluate("""e => {
                const tag=e.tagName.toLowerCase();
                if(tag==='img') return e.complete&&e.naturalWidth>=100;
                if(tag==='svg') return [...e.querySelectorAll('path')].reduce((n,p)=>n+(p.getAttribute('d')||'').length,0)>1000;
                if(tag==='canvas') {
                    try {const d=e.getContext('2d').getImageData(0,0,e.width,e.height).data;
                        let dark=0; for(let i=0;i<d.length;i+=4) if(d[i+3]>200&&d[i]+d[i+1]+d[i+2]<300) dark++;
                        return dark>e.width*e.height*.12;} catch(_) {return false;}
                }
                return false;
            }"""):
                return True
        return False

    def _diagnostics(self):
        directory = Path(__file__).resolve().parents[3] / ".runtime/creator-connectors/douyin"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / "login-diagnostics.json"
        path.write_text(json.dumps({"url": clean_url(self.page.url), "resources": list(self._network),
                                    "console_error_types": list(self._errors)}, ensure_ascii=False, indent=2))
        path.chmod(0o600)

    def _save_pending_dom(self, body):
        """Keep unknown/confirmed login UI private for account integration."""
        signature = (clean_url(self.page.url), body)
        if signature == getattr(self, "_last_ui_snapshot", None):
            return
        directory = Path(__file__).resolve().parents[3] / ".runtime/creator-connectors/douyin"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        controls = self.page.locator("button,a,input,[role=button],[role=dialog]").evaluate_all(
            "es=>es.slice(0,160).map(e=>({tag:e.tagName,classes:e.className,"
            "text:(e.innerText||e.getAttribute('aria-label')||'').slice(0,200),"
            "type:e.getAttribute('type'),placeholder:e.getAttribute('placeholder')}))")
        temporary = directory / "login-ui.json.tmp"
        temporary.write_text(json.dumps({"url": signature[0], "body": body[:14000], "controls": controls},
                                        ensure_ascii=False, indent=2))
        temporary.chmod(0o600)
        temporary.replace(directory / "login-ui.json")
        self._last_ui_snapshot = signature

    def _profile_identity(self):
        if not urlsplit(self.page.url).path.startswith("/creator-micro/"):
            return None
        identifier = self.visible([self.page.locator("[class*=unique_id-]")])
        if identifier is None or not re.fullmatch(r"抖音号[：:]\s*\S{1,64}", identifier.inner_text().strip()):
            return None
        name = self.visible([identifier.locator("..").locator("[class*=left-]")])
        return {"name": name.inner_text().strip() if name is not None else None}

    def _account_logged_in(self):
        # The signed-in home exposes the account's own identity card even when
        # an onboarding tooltip obscures the avatar menu.
        if self._profile_identity() is not None:
            return True
        logout = self.visible([self.page.get_by_text("退出账号", exact=True),
                               self.page.get_by_text("退出登录", exact=True)])
        if logout is not None:
            return True
        # The observed signed-in portal hides its logout control in the avatar
        # dropdown. Opening that menu is read-only; never click the logout item.
        if not urlsplit(self.page.url).path.startswith("/creator-micro/"):
            return False
        avatar = self.visible([self.page.locator("[class*=avatar-wrapper-]")])
        if avatar is None:
            return False
        try:
            avatar.hover(timeout=3000)
            self.page.get_by_text("退出账号", exact=True).wait_for(state="visible", timeout=2000)
            return True
        except BrowserTimeout:
            # The video editor uses a click-triggered account dropdown; its
            # home page used a hover menu in the earlier observed layout.
            try:
                avatar.click(timeout=3000)
                self.page.get_by_text("退出账号", exact=True).wait_for(state="visible", timeout=2000)
                return True
            except BrowserTimeout:
                return False

    def inspect(self):
        state = {"authenticated": False, "status": "unknown", "display_name": None,
                 "url": clean_url(self.page.url), "error": None}
        if urlsplit(self.page.url).hostname != "creator.douyin.com":
            state["error"] = "当前页面不是已核验的抖音官方创作后台"
            return state
        try:
            body = self.page.locator("body").inner_text(timeout=5000)
            panel = self._qr_panel()
            # The landing QR remains visible in the DOM behind the modal and
            # can expire independently. Classify the same QR that we capture,
            # rather than treating another panel's expiry as this QR's expiry.
            qr_text = panel.inner_text(timeout=5000) if panel is not None else body
        except BrowserTimeout:
            state.update(status="network_error", error="抖音官方页面尚未加载完成")
            return state
        verification = douyin_verification(body)
        if verification:
            state.update(status="needs_verification", error=verification["message"], verification=verification)
        elif any(text in qr_text for text in ("二维码已失效", "二维码已过期", "二维码过期", "二维码失效")):
            state["status"] = "qr_expired"
        elif self._qr_ready(panel):
            state["status"] = "waiting_scan"
        elif self._account_logged_in():
            state.update(status="authenticated", authenticated=True,
                         display_name=(self._profile_identity() or {}).get("name"))
        else:
            state.update(status="network_error", error="官方登录界面已打开，但尚未取得可扫描二维码；请刷新或检查网络")
        if state["status"] in {"needs_verification", "authenticated", "network_error"}:
            self._save_pending_dom(body)
        return state

    def login(self, *, refresh=False):
        current = self.inspect()
        if current["authenticated"] or current["status"] == "needs_verification":
            return current
        if current["status"] == "waiting_scan" and not refresh:
            return current
        reset = refresh or current["status"] == "qr_expired"
        modal = self.visible([self.page.locator(".douyin-creator-master-modal-content")])
        if reset and modal is not None:
            # The observed official dialog has no close button. Clicking its
            # surrounding mask dismisses it; reopening requests a fresh QR
            # without reloading the entire creator portal and login SDK.
            self.page.locator(".douyin-creator-master-modal-wrap").click(position={"x": 10, "y": 10})
            modal.wait_for(state="hidden", timeout=10000)
        elif reset or urlsplit(self.page.url).hostname != "creator.douyin.com":
            self.page.goto(HOME_URL, wait_until="commit", timeout=45000)
        if self.visible([self.page.locator(".douyin-creator-master-modal-content")]) is None:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                current = self.inspect()
                if current["authenticated"] or current["status"] == "needs_verification":
                    return current
                entry = self.visible([self.page.get_by_role("button", name="登录后使用丰富的作品体裁", exact=True)])
                if entry is not None:
                    entry.click()
                    break
                self.page.wait_for_timeout(500)
            else:
                self._diagnostics()
                return self.inspect()
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            current = self.inspect()
            if current["status"] in {"waiting_scan", "needs_verification", "authenticated", "qr_expired"}:
                break
            self.page.wait_for_timeout(1500)
        self._diagnostics()
        return current

    @staticmethod
    def _login_pixels(png):
        """Reject blank, logo-only and clipped captures without decoding login data."""
        from io import BytesIO
        from PIL import Image

        with Image.open(BytesIO(png)) as image:
            width, height = image.size
            if min(width, height) < 100 or not .9 <= width / height <= 1.1:
                return False
            gray = image.convert('L')
        w, h = width // 4, height // 4
        for x, y in ((0, 0), (width - w, 0), (0, height - h)):
            hist = gray.crop((x, y, x + w, y + h)).histogram()
            if min(sum(hist[:110]), sum(hist[160:])) < w * h * .12:
                return False
        return True

    def capture_login_image(self, path: Path):
        state = self.inspect()
        panel = self._qr_panel()
        if state["authenticated"] or state["status"] != "waiting_scan" or not self._qr_ready(panel):
            return False
        region = self.visible([panel.locator(".YJz68tAT")])
        return self.save_login_region(region, path, timeout=1500, validate=self._login_pixels)

    def _dismiss_editor_tips(self):
        for name in ("完成", "我知道了"):
            tip = self.visible([self.page.get_by_role("button", name=name, exact=True)])
            if tip is not None:
                tip.click(timeout=3000)

    def _location_control(self):
        # Observed official location combobox, distinct from the hot-topic box.
        control = self.page.locator('.semi-select-filterable.semi-select-no-arrow')
        if control.count() != 1:
            raise ValueError("无法唯一定位官方作品位置控件，未提交")
        return control

    @staticmethod
    def _location_selection(control):
        text = control.locator('.semi-select-selection-text').inner_text().strip()
        return '' if text in {'', '输入地理位置', '请选择位置', '不添加位置'} else text

    def set_publication_location(self, payload):
        from services.factory_publication_location import requested_location
        requested = requested_location(payload)
        self._verified_location = None
        control = self._location_control()
        if requested['mode'] == 'none':
            if self._location_selection(control):
                control.hover(timeout=3000)
                clear = control.locator('.semi-select-clear')
                if clear.count() != 1 or not clear.is_visible():
                    raise ValueError('官方默认作品位置无法清空，未点击提交')
                clear.click(timeout=5000)
                deadline = time.monotonic() + 5
                while self._location_selection(control) and time.monotonic() < deadline:
                    self.page.wait_for_timeout(100)
                if self._location_selection(control):
                    raise ValueError('官方作品位置仍有默认值，未点击提交')
            selected, option_text, status = '', '', 'not_set'
        else:
            name = requested['name']
            if 'semi-select-open' not in (control.get_attribute('class') or ''):
                control.click()
            option = self.page.get_by_role('option').filter(
                has=self.page.get_by_text(name, exact=True))
            if option.count() != 1 or not option.is_visible():
                field = control.locator('input')
                field.fill('')
                field.fill(name)
            try:
                option.wait_for(state='visible', timeout=15000)
            except BrowserTimeout:
                raise ValueError('官方地点搜索未找到指定场馆；可能受当前可选城市限制，未选择其他地点或点击提交') from None
            if option.count() != 1:
                raise ValueError('官方地点搜索结果不唯一，未点击提交')
            option_text = option.inner_text().strip()
            if not all(term in option_text for term in requested['address_match_terms']):
                raise ValueError('官方地点名称对应的地址不符，未点击提交')
            option.click()
            selected = self._location_selection(control)
            if selected != name:
                raise ValueError('官方作品地点尚未正确选中，未点击提交')
            status = 'selected'
        self._verified_location = {
            'status': status, 'selected_text': selected, 'official_option_text': option_text,
            'requested_location': requested, 'item_id': payload.get('item_id'),
            'verification_method': 'official_editor_location',
            'city': requested.get('city'), 'country': requested.get('country'),
            'attendance_claim': False,
        }
        return dict(self._verified_location)

    def require_publication_location(self, prepared):
        from services.factory_publication_location import requested_location
        requested = requested_location(prepared)
        evidence = getattr(self, '_verified_location', None)
        if (not evidence or evidence.get('requested_location') != requested
                or evidence.get('item_id') != prepared.get('item_id')):
            message = '作品位置北京尚未在官方表单核验' if requested['mode'] == 'legacy_city' else '本条作品地点尚未在官方表单核验'
            raise ValueError(message + '，未点击提交')
        expected = '' if requested['mode'] == 'none' else requested['name']
        if self._location_selection(self._location_control()) != expected:
            raise ValueError('作品位置在准备后发生变化，未点击提交')

    def _download_options(self):
        # Observed official 保存权限 group. Its inputs are checkboxes and their
        # native checked flags can lag behind the controlled label state.
        group = self.page.locator('[class*="download-content-"]')
        if group.count() != 1 or not group.is_visible():
            raise ValueError("无法唯一定位抖音官方保存权限，未提交")
        allow = group.locator('label').filter(has=self.page.get_by_text('允许', exact=True))
        deny = group.locator('label').filter(has=self.page.get_by_text('不允许', exact=True))
        if allow.count() != 1 or deny.count() != 1:
            raise ValueError("官方保存权限选项不明确，未提交")
        return allow, deny

    def set_download_permission(self, payload):
        if payload.get('allow_download') is not False:
            raise ValueError("本账号必须禁止作品下载，未提交")
        self._verified_download = None
        allow, deny = self._download_options()
        deny.click(timeout=5000)
        try:
            expect(deny).to_have_attribute('data-checked', 'true', timeout=5000)
            expect(allow).to_have_attribute('data-checked', 'false', timeout=5000)
        except AssertionError as exc:
            raise ValueError("官方不允许保存尚未生效，未提交") from exc
        self._verified_download = {'allow_download': False, 'selected_text': '不允许',
                                   'verification_method': 'official_editor_save_permission',
                                   'item_id': payload.get('item_id')}
        return dict(self._verified_download)

    def require_download_permission(self, prepared):
        evidence = getattr(self, '_verified_download', None)
        if (prepared.get('allow_download') is not False or not evidence
                or evidence.get('allow_download') is not False
                or evidence.get('item_id') != prepared.get('item_id')):
            raise ValueError("作品禁止下载尚未在官方表单核验，未点击提交")
        allow, deny = self._download_options()
        if deny.get_attribute('data-checked') != 'true' or allow.get_attribute('data-checked') != 'false':
            raise ValueError("官方保存权限在准备后发生变化，未点击提交")

    def _hot_board(self, page):
        page.goto(BOARD_URL, wait_until='commit', timeout=12000)
        page.get_by_text('创作热点', exact=True).click(timeout=12000)
        if urlsplit(page.url).hostname != self.portal_host:
            raise ValueError('热榜暂未进入抖音创作者后台')
        cards = page.locator(HOT_CARD).filter(has=page.get_by_text('发布视频', exact=True))
        cards.first.wait_for(timeout=9000)
        for _ in range(4):
            count = cards.count()
            if count >= 50:
                break
            cards.last.scroll_into_view_if_needed(timeout=2000)
            try:
                page.wait_for_function('(count) => document.querySelectorAll(\'[class^="each-card-"]\').length > count',
                                       arg=count, timeout=1200)
            except BrowserTimeout:
                break
        return cards.evaluate_all('''(cards, titleSelector) => cards.slice(0, 50).flatMap(card => {
            const title = (card.querySelector(titleSelector)?.innerText || '').trim();
            const lines = (card.innerText || '').split('\\n').map(x => x.trim());
            const rank = Number(lines[0]);
            const category = lines.find(x => x.startsWith('所属分类·'))?.slice(5) || '';
            return title && title.length <= 100 && rank > 0 ? [{title, rank, category}] : [];
        })''', HOT_TITLE)

    def read_hot_topics(self):
        page = self.page.context.new_page()
        try:
            return self._hot_board(page)
        finally:
            page.close()

    def _open_hot_topic_upload(self, payload):
        subjects = [payload.get('title'), *payload.get('hotspot_subjects', [])]
        snapshot = board_snapshot()
        if snapshot and not match_topic(snapshot, subjects):
            return {'status': 'no_match'}
        try:
            topic = match_topic(self._hot_board(self.page), subjects)
            if not topic:
                return {'status': 'no_match'}
            card = self.page.locator(HOT_CARD).filter(has=self.page.get_by_text(topic['title'], exact=True))
            if card.count() != 1:
                return {'status': 'unavailable'}
            card.get_by_text('发布视频', exact=True).click(timeout=5000)
            dialog = self.page.locator('.douyin-creator-common-modal-content').filter(
                has_text='确定要发布热点同款视频吗')
            dialog.get_by_text('确定', exact=True).click(timeout=5000)
            self.page.wait_for_url(f'https://{self.portal_host}{HOT_UPLOAD}?**', timeout=8000)
            parameters = parse_qs(urlsplit(self.page.url).query)
            if parameters.get('hotspot') != [topic['title']]:
                return {'status': 'unavailable'}
        except (BrowserError, ValueError):
            return {'status': 'unavailable'}
        return {'status': 'opened', 'item_id': payload['item_id'], **topic, 'board_url': BOARD_URL}

    def _require_hot_topic(self, prepared):
        hotspot = getattr(self, '_verified_hotspot', None)
        if not hotspot:
            return
        if hotspot['item_id'] != prepared['item_id']:
            raise ValueError('热点话题与当前作品不一致，未点击提交')
        section = self.page.locator('[class^="content-"]').filter(has=self.page.get_by_text('关联热点', exact=True))
        topics = section.get_by_text(hotspot['title'], exact=True)
        if not any(topic.is_visible() for topic in topics.all()):
            raise ValueError('官方发布表单未核验到所选热点，未点击提交')

    def _check_transfer_error(self):
        # The re-upload control appears on a failed transfer as well.
        if self.page.get_by_text("上传失败", exact=False).first.is_visible():
            raise ValueError("抖音显示视频上传失败，未点击提交")

    def prepare(self, payload):
        self._verified_hotspot = None
        hotspot = (self._open_hot_topic_upload(payload) if 'hotspot_subjects' in payload
                   else {'status': 'not_requested'})
        if hotspot['status'] == 'opened':
            self._verified_hotspot = {**hotspot, 'status': 'linked'}
        else:
            self.page.goto("https://creator.douyin.com/creator-micro/content/upload", wait_until="domcontentloaded", timeout=45000)
        self.page.locator('input[type=file][accept*="video"]').first.set_input_files(payload["video_path"], timeout=30000)
        title = self.page.get_by_placeholder("填写作品标题，为作品获得更多流量")
        title.wait_for(state="visible", timeout=90000)
        # The actual preview/re-upload control appears after the transfer ends.
        # A 21 MiB clip was still transferring at 64% after three minutes.
        # Allow slower uplinks while retaining the official completion gate
        # and the twenty-minute cap.
        upload_timeout = min(1200000, max(180000,
            int(Path(payload["video_path"]).stat().st_size * 1000 / (40 * 1024))))
        # A failed transfer renders a single combined message. Waiting for
        # the exact success control alone would run out the full upload timer.
        terminal = re.compile(r"^(?:重新上传|上传失败[，, ]*重新上传)$")
        self.page.get_by_text(terminal).wait_for(state="visible", timeout=upload_timeout)
        self._check_transfer_error()
        self._dismiss_editor_tips()
        title.fill(payload["title"])
        from services.factory_short_caption import caption_text
        caption = caption_text(payload.get("caption", ""), payload.get("tags", []))
        self.page.locator('[contenteditable=true]').fill(caption.strip())
        self.page.get_by_text("请选择自主声明", exact=True).click()
        disclosure = self.page.locator("label.semi-radio").filter(has_text="内容由AI生成")
        disclosure.click()
        # This portal reuses name="default" across unrelated radio groups.
        # Native checked can be cleared by other controls while Semi's
        # controlled AI choice remains selected. Verify the observed official
        # selected state, then also require the saved AI label before submit.
        try:
            expect(disclosure).to_have_class(re.compile(r'(?:^|\s)semi-radio-checked(?:\s|$)'), timeout=5000)
        except AssertionError as exc:
            raise ValueError("官方AI生成声明未选中，停止准备，不会提交") from exc
        self.page.get_by_role("button", name="确定", exact=True).click()
        # Keep Douyin's native video frame, even for an older queued payload.
        self._prepared_title = payload["title"]
        location = self.set_publication_location(payload)
        download = self.set_download_permission(payload)
        self.publication_control(payload, payload)
        return {"status": "prepared", "uploaded": True, "ai_disclosure": "内容由AI生成", "location_evidence": location,
                "download_permission_evidence": download,
                'hot_topic': self._verified_hotspot or hotspot,
                "message": "视频、文案、AI声明及禁止下载已核验，封面沿用平台视频画面，等待提交"}

    def publication_control(self, payload, prepared):
        address = urlsplit(self.page.url)
        # Normal uploads also land on /publish with only an enter_from
        # parameter. Keep hotspot and existing-item routes separate.
        query = parse_qs(address.query, keep_blank_values=True)
        normal_upload = (
            set(query) == {'enter_from'} and len(query['enter_from']) == 1
            and bool(query['enter_from'][0]) and bool(prepared.get('item_id'))
            and prepared['item_id'] == payload.get('item_id')
            and getattr(self, '_prepared_title', None) == prepared.get('title')
        )
        editor = address.path == '/creator-micro/content/post/video' or (
            address.path == HOT_UPLOAD and (getattr(self, '_verified_hotspot', None) or normal_upload)
        )
        if address.scheme != 'https' or address.netloc != self.portal_host or not editor:
            raise ValueError("当前不是这条作品的官方发布表单，未点击提交")
        self._check_transfer_error()
        self.require_publication_location(prepared)
        if prepared.get("ai_generated") is not True:
            raise ValueError("未记录本作品AI生成声明，未点击提交")
        if self.page.get_by_placeholder("填写作品标题，为作品获得更多流量").input_value() != prepared["title"]:
            raise ValueError("发布表单的标题与已准备作品不一致")
        if self.visible([self.page.get_by_text("内容由AI生成", exact=True)]) is None:
            raise ValueError("未核验到AI内容声明，尚未提交")
        if self.visible([self.page.get_by_text("重新上传", exact=True)]) is None:
            raise ValueError("视频上传尚未完成")
        self.require_download_permission(prepared)
        self._require_hot_topic(prepared)
        return self.page.get_by_role("button", name="发布", exact=True)
