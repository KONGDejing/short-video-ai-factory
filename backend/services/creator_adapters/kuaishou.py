"""Kuaishou official creator login, based on its observed passport DOM."""
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError as BrowserTimeout

from .base import BaseAdapter, clean_url
from .submission import SubmissionWatch

HOME_URL = "https://cp.kuaishou.com/"
OFFICIAL_HOSTS = {"cp.kuaishou.com", "passport.kuaishou.com"}
UPLOAD_FINISH_PATH = "/rest/cp/works/v2/video/pc/upload/finish"


class Adapter(SubmissionWatch, BaseAdapter):
    supports_prepare = True
    supports_publish = True
    portal_host = "cp.kuaishou.com"

    def _account_identity(self):
        address = urlsplit(self.page.url)
        if address.hostname != "cp.kuaishou.com" or address.path in {"", "/", "/login"}:
            return None
        # Observed signed-in header: account name and avatar inside its account
        # dropdown. Do not use names from comments or public creator examples.
        name = self.visible([self.page.locator(".header-bar .user-info-dpd .user-info-name")])
        avatar = self.visible([self.page.locator(".header-bar .user-info-dpd .user-info-avatar")])
        if name is None or avatar is None:
            return None
        value = name.inner_text().strip()
        if not value or len(value) > 60 or value in {"登录", "立即登录", "未登录"}:
            return None
        return {"name": value}

    def _qr_panel(self):
        qr = self.visible([self.page.locator("#login-form .qr-login")])
        return self.visible([self.page.locator("#login-form")]) if qr is not None else None

    def _save_pending_dom(self, body):
        directory = Path(__file__).resolve().parents[3] / ".runtime/creator-connectors/kuaishou"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)
        destination = directory / "dom-after-login.json"
        controls = self.page.locator("button,a,input,[role=button],[contenteditable=true]").evaluate_all(
            "els=>els.map(e=>({tag:e.tagName,text:(e.innerText||e.getAttribute('aria-label')||'').slice(0,120),"
            "type:e.getAttribute('type'),placeholder:e.getAttribute('placeholder'),classes:e.className})).slice(0,160)")
        destination.write_text(json.dumps({"url": clean_url(self.page.url), "body": body[:14000], "controls": controls}, ensure_ascii=False, indent=2))
        destination.chmod(0o600)

    def inspect(self):
        host = urlsplit(self.page.url).hostname
        state = {"authenticated": False, "status": "unknown", "display_name": None, "url": clean_url(self.page.url)}
        if host not in OFFICIAL_HOSTS:
            state["error"] = "当前页面不是已核验的快手创作后台或官方登录域名"
            return state
        try:
            body = self.page.locator("body").inner_text(timeout=5000)
        except BrowserTimeout:
            state.update(status="network_error", error="快手官方页面尚未加载完成")
            return state
        if any(word in body for word in ("安全验证", "身份验证", "验证身份", "请完成验证", "异常访问", "请在手机上确认", "扫码成功", "扫描成功", "登录确认")):
            state.update(status="needs_verification", error="请在官方页面或快手客户端完成验证/登录确认")
        elif any(word in body for word in ("二维码已失效", "二维码已过期", "二维码过期", "二维码失效", "点击刷新")):
            state["status"] = "qr_expired"
        elif self._qr_panel() is not None:
            image = self.visible([self.page.locator("#login-form .qr-login .qrcode img")])
            if image is not None and image.evaluate("img=>img.complete && img.naturalWidth>=100"):
                state["status"] = "waiting_scan"
            else:
                state.update(status="network_error", error="官方扫码区域已加载，但二维码图像尚未就绪")
        elif host == "cp.kuaishou.com":
            login_button = self.visible([self.page.get_by_text("立即登录", exact=True)])
            if login_button is not None:
                state.update(status="unknown", error="官方首页尚未切换到扫码登录")
            elif body.strip():
                identity = self._account_identity()
                logout = self.visible([self.page.get_by_text("退出登录", exact=True)])
                if identity is not None or logout is not None:
                    state.update(authenticated=True, status="authenticated",
                                 display_name=(identity or {}).get("name"))
                else:
                    state["error"] = "页面已进入创作后台，仍需核验真实账号状态与上传控件"
                self._save_pending_dom(body)
            else:
                state.update(status="network_error", error="快手创作后台内容尚未加载")
        else:
            state.update(status="network_error", error="官方登录组件尚未生成可扫描二维码")
        return state

    def login(self, *, refresh=False):
        current = self.inspect()
        if current["authenticated"] or current["status"] == "needs_verification":
            return current
        if current["status"] == "waiting_scan" and not refresh:
            return current
        if current["status"] == "qr_expired":
            button = self.visible([self.page.get_by_text("点击刷新", exact=True)])
            if button is not None:
                button.click()
                for _ in range(30):
                    self.page.wait_for_timeout(500)
                    current = self.inspect()
                    if current["status"] in {"waiting_scan", "needs_verification", "authenticated"}:
                        return current
        host = urlsplit(self.page.url).hostname
        if host != "passport.kuaishou.com":
            self.page.goto(HOME_URL, wait_until="domcontentloaded", timeout=45000)
            try:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    current = self.inspect()
                    if current["authenticated"] or current["status"] == "needs_verification":
                        return current
                    if urlsplit(self.page.url).hostname == "passport.kuaishou.com":
                        break
                    entry = self.visible([self.page.get_by_text("立即登录", exact=True)])
                    if entry is not None:
                        entry.click()
                        self.page.wait_for_url("https://passport.kuaishou.com/**", timeout=30000)
                        break
                    self.page.wait_for_timeout(500)
                else:
                    return self.inspect()
            except BrowserTimeout:
                return self.inspect()
        elif refresh or current["status"] == "qr_expired":
            self.page.reload(wait_until="domcontentloaded", timeout=45000)
        if self._qr_panel() is None:
            try:
                switch = self.page.get_by_text("扫码登录", exact=True)
                switch.wait_for(state="visible", timeout=30000)
                switch.click()
            except BrowserTimeout:
                return self.inspect()
        try:
            self.page.locator("#login-form .qr-login .qrcode img").wait_for(state="visible", timeout=20000)
            self.page.wait_for_timeout(1000)
        except BrowserTimeout:
            pass
        return self.inspect()

    def capture_login_image(self, path: Path):
        state = self.inspect()
        if state["authenticated"] or state["status"] != "waiting_scan":
            return False
        region = self.visible([self.page.locator("#login-form .qr-login .qrcode")])
        return self.save_login_region(region, path)

    def _dismiss_editor_tour(self):
        for _ in range(5):
            control = self.visible([self.page.get_by_text("立刻体验", exact=True),
                                    self.page.get_by_text("下一步", exact=True)])
            if control is None:
                break
            control.click(timeout=5000)
            self.page.wait_for_timeout(300)

    def _cover_preview(self):
        return self.visible([
            self.page.locator('[class*="default-cover"] img'),
            self.page.locator('[class*="cover-preview"] img'),
        ])

    @staticmethod
    def _cover_pixels_digest(preview):
        # The creator app replaces blob URLs after applying a cover. Bind the
        # rendered pixels, not that temporary URL, and fail closed on CORS/error.
        try:
            digest = preview.evaluate('''async img => {
                if (!img.complete || !img.naturalWidth) return null;
                const canvas = document.createElement('canvas');
                canvas.width = img.naturalWidth; canvas.height = img.naturalHeight;
                const context = canvas.getContext('2d');
                context.drawImage(img, 0, 0);
                const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
                const bytes = new Uint8Array(await crypto.subtle.digest('SHA-256', pixels));
                return canvas.width + 'x' + canvas.height + ':' +
                    [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
            }''')
        except Exception:
            raise ValueError('无法核验快手封面的图像内容，未点击发布') from None
        if not isinstance(digest, str) or not re.fullmatch(r'\d+x\d+:[0-9a-f]{64}', digest):
            raise ValueError('快手封面图像尚未加载完成，未点击发布')
        return digest

    def _observe_cover_upload(self, response):
        address = urlsplit(response.url)
        paths = {
            '/rest/cp/works/v2/video/pc/upload/cover/upload',
            '/rest/cp/works/v4/video/pc/cover/edit/cover/upload',
        }
        if (address.scheme != 'https' or address.hostname != self.portal_host
                or address.path not in paths or response.status != 200
                or response.request.method != 'POST'):
            return
        try:
            value = response.json()
        except Exception:
            return
        if not isinstance(value, dict) or type(value.get('result')) is not int:
            return
        data = value.get('data')
        if (value['result'] == 1 and isinstance(data, dict)
                and isinstance(data.get('coverKey'), str) and data['coverKey']):
            # Do not retain the signed CDN URL or private storage key.
            self._cover_upload_received = True

    @staticmethod
    def _matches_cover(preview, path):
        """Compare the selected poster with the approved file, not with itself.

        Downsampling tolerates the official JPEG recompression, while the
        aspect-ratio check rejects a silently cropped or letterboxed cover.
        """
        import base64
        from PIL import Image, ImageChops, ImageStat
        import io

        # A single browser draw from two different resolutions to 64px
        # undersamples fine lettering. Read the intrinsic pixels, then use the
        # same antialiasing filter for both images at the same resolution.
        try:
            raster = preview.evaluate("""img => {
                if (!img.complete || !img.naturalWidth || !img.naturalHeight ||
                    img.naturalWidth * img.naturalHeight > 12000000) return null;
                const canvas = document.createElement('canvas');
                canvas.width = img.naturalWidth; canvas.height = img.naturalHeight;
                canvas.getContext('2d').drawImage(img, 0, 0);
                return canvas.toDataURL('image/png').split(',')[1];
            }""")
            if not isinstance(raster, str) or not raster:
                return False
            with Image.open(io.BytesIO(base64.b64decode(raster, validate=True))) as actual, Image.open(path) as expected:
                if abs((actual.width / actual.height) / (expected.width / expected.height) - 1) > .02:
                    return False
                size = (192, 256)
                a = actual.convert('RGB').resize(size, Image.Resampling.LANCZOS)
                b = expected.convert('RGB').resize(size, Image.Resampling.LANCZOS)
                error = sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / (3 * 255)
                return error <= .04
        except Exception:
            return False

    def _open_cover_editor(self):
        # The first click can be lost when the official uploader replaces the
        # initial preview. Only retry opening an absent dialog, never saving
        # the file or submitting the video.
        tab = self.page.get_by_text('上传封面', exact=True)
        for attempt in range(3):
            if tab.is_visible():
                return tab
            if not self.page.locator('[role="dialog"]:visible, .ant-modal:visible').count():
                self.page.locator('[class*="default-cover"]').first.click(timeout=8000)
            try:
                tab.wait_for(state='visible', timeout=5000)
                return tab
            except BrowserTimeout:
                if attempt == 2:
                    raise

    def set_cover(self, payload):
        from services.factory_branding import file_sha256
        import hashlib

        self._verified_cover = None
        if not payload.get('cover_path'):
            return None
        path = Path(payload['cover_path'])
        digest = file_sha256(path)
        self._cover_upload_received = False
        self.page.on('response', self._observe_cover_upload)
        stage = '打开封面设置'
        try:
            # The form's hidden input can upload a file without selecting it.
            # Use the visible official upload tab and commit its crop instead.
            tab = self._open_cover_editor()
            stage = '切换上传封面'
            tab.click()
            stage = '选择原始比例'
            self.page.get_by_text('原始比例', exact=True).click()
            clear = self.visible([self.page.get_by_text('清空上传', exact=True)])
            if clear is not None:
                clear.click()
            stage = '选择定稿图片'
            with self.page.expect_file_chooser() as chooser:
                self.page.get_by_role('button', name='上传图片', exact=True).click()
            chooser.value.set_files(str(path))
            stage = '确认保存封面'
            self.page.get_by_role('button', name='确认', exact=True).click()
            tab.wait_for(state='hidden', timeout=180000)
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                preview = self._cover_preview()
                src = preview.get_attribute('src') if preview is not None else None
                if (self._cover_upload_received and src
                        and self._matches_cover(preview, path)):
                    self._verified_cover = {
                        'status': 'applied', 'item_id': payload['item_id'],
                        'file_sha256': digest,
                        'preview_sha256': hashlib.sha256(src.encode()).hexdigest(),
                        'pixels_sha256': self._cover_pixels_digest(preview),
                        'method': 'official_upload_tab_confirm_and_expected_image_match',
                    }
                    return dict(self._verified_cover)
                self.page.wait_for_timeout(250)
        except BrowserTimeout:
            raise ValueError(f'快手封面步骤“{stage}”超时，未点击发布') from None
        finally:
            self.page.remove_listener('response', self._observe_cover_upload)
        raise ValueError('快手封面未与定稿标题海报匹配，未点击发布')

    def require_cover(self, payload):
        from services.factory_branding import file_sha256

        if not payload.get('cover_path'):
            return
        evidence = getattr(self, '_verified_cover', None)
        if (not evidence or evidence.get('status') != 'applied'
                or evidence.get('item_id') != payload['item_id']
                or evidence.get('file_sha256') != file_sha256(payload['cover_path'])):
            raise ValueError('快手定稿封面缺少本条作品的应用证据，未点击发布')
        preview = self._cover_preview()
        src = preview.get_attribute('src') if preview is not None else None
        if (not src or not preview.evaluate('img=>img.complete && img.naturalWidth>0')
                or self._cover_pixels_digest(preview) != evidence.get('pixels_sha256')):
            raise ValueError('快手封面预览已变化或尚未加载，未点击发布')

    def _observe_upload_finish(self, response):
        address = urlsplit(response.url)
        if (address.scheme != "https" or address.hostname != self.portal_host
                or address.path != UPLOAD_FINISH_PATH or response.request.method != "POST"
                or response.status != 200):
            return
        try:
            value = response.json()
        except Exception:
            return
        if not isinstance(value, dict) or type(value.get("result")) is not int:
            return
        if value["result"] != 1:
            self._upload_error = value["result"]
            return
        data = value.get("data")
        if (not isinstance(data, dict) or type(data.get("fileId")) is not int or data["fileId"] <= 0
                or type(data.get("videoDuration")) is not int or data["videoDuration"] <= 0):
            return
        self._upload_receipt = {"type": "upload_receipt", "success": True,
            "url": clean_url(response.url), "file_id": str(data["fileId"]), "duration_ms": data["videoDuration"]}

    def _wait_for_upload(self, timeout=600):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._upload_error is not None:
                raise ValueError(f"快手上传完成接口返回错误码 {self._upload_error}，未进入提交步骤")
            if self._upload_receipt:
                return self._upload_receipt
            self.page.wait_for_timeout(500)
        raise ValueError("尚未取得快手官方上传完成回执，已保留表单，未点击发布")

    def _location_control_visible(self):
        # Do not mistake a caption mentioning a place for an editor control.
        labels = self.page.locator('label,[class*=form-item-label],button,[role=button]').filter(
            has_text=re.compile(r'^\s*(?:作品)?(?:位置|地点|所在地|添加位置|添加地点)\s*[：:]?\s*$'))
        return any(label.is_visible() for label in labels.all())

    def _location_fields(self):
        """Observed official row: region cascader + dependent searchable POI."""
        labels = self.page.locator('label:visible').filter(has_text=re.compile(r'^\s*添加地点\s*$'))
        if labels.count() != 1:
            raise ValueError('快手地点控件未识别，无法确认默认位置已清空，未点击提交')
        address = urlsplit(self.page.url)
        if (address.scheme != 'https' or address.hostname != self.portal_host
                or address.path != '/article/publish/video'):
            raise ValueError('当前不是快手官方发布表单，无法检查地点')
        row = labels.locator('..')
        region = row.locator('.ant-select.ant-cascader:visible')
        detail = row.locator('.ant-select:not(.ant-cascader):visible')
        if row.locator('.ant-select:visible').count() != 2 or region.count() != 1 or detail.count() != 1:
            raise ValueError('快手地区和详细地址控件结构未识别，无法确认默认位置已清空')
        return {'region': region, 'detail': detail}

    @staticmethod
    def _location_state(fields):
        placeholders = {'region': '请选择所在地区', 'detail': '请输入视频详细地址，让同城老铁看见你'}
        state = {}
        for key, field in fields.items():
            # React can replace the controls after a clear click. Read each
            # field atomically rather than mixing counts/text across renders.
            # Hidden selected nodes also count as evidence of a retained value.
            snapshot = field.evaluate("""e => {
                const visible = n => n.getClientRects().length > 0
                    && getComputedStyle(n).visibility !== 'hidden';
                return {
                    inputs: Array.from(e.querySelectorAll('input[role=combobox]'))
                        .map(n => ({value: n.value, disabled: n.disabled})),
                    selected: Array.from(e.querySelectorAll('.ant-select-selection-item'))
                        .map(n => n.textContent.trim()),
                    placeholders: Array.from(e.querySelectorAll('.ant-select-selection-placeholder'))
                        .filter(visible).map(n => n.textContent.trim())
                };
            }""")
            inputs, selected, placeholder = (snapshot['inputs'], snapshot['selected'], snapshot['placeholders'])
            if len(inputs) != 1 or len(selected) > 1 or len(placeholder) > 1:
                raise ValueError('快手地点选中状态无法核验，未点击提交')
            value = inputs[0]['value'].strip()
            text = selected[0] if selected else ''
            if ((selected and (not text or placeholder))
                    or (placeholder and placeholder[0] != placeholders[key])
                    or (not selected and not placeholder and not value)):
                raise ValueError('快手地点占位或选中值无法核验，未点击提交')
            state[key] = {'selected': text, 'search': value, 'disabled': inputs[0]['disabled'],
                          'empty': not selected and len(placeholder) == 1 and not value}
        return state

    @staticmethod
    def _location_is_empty(state):
        # In the observed form, clearing the region also disables the POI field.
        return (state['region']['empty'] and not state['region']['disabled']
                and state['detail']['empty'] and state['detail']['disabled'])

    def _clear_location(self, fields):
        changed = False
        # Clear a selected POI before its parent region disables its control.
        for key in ('detail', 'region'):
            state = self._location_state(fields)[key]
            if state['empty']:
                continue
            field = fields[key]
            try:
                if state['selected']:
                    field.hover(timeout=3000)
                    clear = field.locator('.ant-select-clear:visible')
                    if clear.count() != 1 or state['disabled']:
                        raise ValueError('快手默认作品位置无法清空，未点击提交')
                    clear.click(timeout=5000)
                elif state['search']:
                    entry = field.locator('input[role=combobox]')
                    if state['disabled'] or entry.get_attribute('readonly') is not None:
                        raise ValueError('快手地点搜索内容无法清空，未点击提交')
                    entry.fill('')
                    entry.press('Escape')
                changed = True
            except BrowserTimeout:
                raise ValueError('快手默认作品位置清空操作未完成，未点击提交') from None
        for _ in range(20):
            if self._location_is_empty(self._location_state(self._location_fields())):
                return changed
            self.page.wait_for_timeout(100)
        raise ValueError('快手作品地点仍有默认值或联动状态未清空，未点击提交')

    def set_publication_location(self, payload):
        from services.factory_publication_location import requested_location
        requested = requested_location(payload)
        self._verified_location = None
        if requested['mode'] != 'none':
            raise ValueError('快手PC发布页的指定地点功能尚未核验（unsupported），未上传或提交')
        if self._location_control_visible():
            changed = self._clear_location(self._location_fields())
            self._verified_location = {
                'status': 'not_set', 'requested_location': requested,
                'item_id': payload.get('item_id'), 'selected_text': '',
                'verification_method': 'official_editor_empty_region_and_poi',
                'cleared_previous_value': changed, 'attendance_claim': False,
                'message': '已核验地区与详细地址均未设置；不代表IP属地已改变',
            }
            return dict(self._verified_location)
        self._verified_location = {
            'status': 'unsupported', 'requested_location': requested,
            'item_id': payload.get('item_id'), 'selected_text': None,
            'verification_method': 'official_editor_no_verified_location_control',
            'message': '当前PC发布表单未发现可核验地点控件，未设置地点；不代表IP属地已改变',
            'attendance_claim': False,
        }
        return dict(self._verified_location)

    def require_publication_location(self, prepared):
        from services.factory_publication_location import requested_location
        requested = requested_location(prepared)
        evidence = getattr(self, '_verified_location', None)
        if requested['mode'] != 'none':
            raise ValueError('快手PC指定地点尚未核验（unsupported），未点击提交')
        if (not evidence or evidence.get('requested_location') != requested
                or evidence.get('item_id') != prepared.get('item_id')):
            raise ValueError('本条快手作品地点检查未完成，未点击提交')
        if evidence.get('status') == 'not_set':
            try:
                unchanged = (self._location_control_visible()
                             and self._location_is_empty(self._location_state(self._location_fields())))
            except ValueError:
                unchanged = False
            if not unchanged:
                raise ValueError('快手地点控件在准备后发生变化，未点击提交')
        elif evidence.get('status') != 'unsupported' or self._location_control_visible():
            raise ValueError('快手地点控件在准备后发生变化，未点击提交')

    def _download_control(self):
        # Avoid matching sibling switches such as 同框 and 同城. The Ant checkbox
        # input can itself be transparent, so click only its visible label.
        label = self.page.get_by_text("允许下载此作品", exact=True)
        if label.count() != 1 or not label.is_visible():
            raise ValueError("快手无法唯一定位允许下载此作品，未提交")
        box = label.locator(
            'xpath=ancestor-or-self::*[.//input[@type="checkbox"] or '
            'descendant-or-self::*[@role="switch" or @role="checkbox"]][1]'
        )
        if box.count() != 1 or box.inner_text(timeout=1500).strip() != "允许下载此作品":
            raise ValueError("快手下载权限与其他选项无法区分，未提交")
        native = box.locator('input[type=checkbox]')
        if native.count() == 1 and not box.locator('[role=switch], [role=checkbox]:not(input)').count():
            control = native
        else:
            control = box.locator('xpath=descendant-or-self::*[@role="switch" or @role="checkbox"]')
            if native.count() or control.count() != 1 or not control.is_visible():
                raise ValueError("快手下载开关无法唯一核验，未提交")
        return label, control

    @staticmethod
    def _download_enabled(control):
        state = control.evaluate("""el => {
            if (el.tagName === 'INPUT') return el.indeterminate ? null : el.checked;
            const v = el.getAttribute('aria-checked');
            return v === 'true' ? true : v === 'false' ? false : null;
        }""", timeout=2000)
        if type(state) is not bool:
            raise ValueError("快手下载权限状态不明确，未提交")
        return state

    def set_download_permission(self, payload):
        self._verified_download = None
        if payload.get('allow_download') is not False:
            raise ValueError("快手必须禁止下载此作品，未提交")
        label, control = self._download_control()
        if self._download_enabled(control):
            if not control.is_enabled():
                raise ValueError("快手下载权限不可更改，未提交")
            target = label if control.evaluate("el => el.tagName === 'INPUT'") else control
            target.click(timeout=4000)
            self.page.wait_for_timeout(350)
        if self._download_enabled(self._download_control()[1]):
            raise ValueError("快手允许下载此作品仍已开启，未提交")
        self._verified_download = {'allow_download': False, 'item_id': payload['item_id'],
                                   'verification_method': 'official_editor_download_unchecked'}
        return dict(self._verified_download)

    def require_download_permission(self, prepared):
        evidence = getattr(self, '_verified_download', None)
        if (prepared.get('allow_download') is not False or not evidence
                or evidence.get('allow_download') is not False
                or evidence.get('item_id') != prepared.get('item_id')):
            raise ValueError("快手尚未核验本作品下载权限，未提交")
        if self._download_enabled(self._download_control()[1]):
            raise ValueError("快手下载权限发生变化，未提交")

    def prepare(self, payload):
        from services.factory_publication_location import requested_location
        if requested_location(payload)['mode'] != 'none':
            raise ValueError('快手PC指定地点尚未核验（unsupported），未上传或提交')
        # The home shortcut opens a new tab. Navigate to its observed official
        # target in this owned page so login inspection and publishing share it.
        self._upload_receipt, self._upload_error, self._verified_upload_item = None, None, None
        self.page.goto("https://cp.kuaishou.com/article/publish/video", wait_until="domcontentloaded", timeout=45000)
        self.page.on("response", self._observe_upload_finish)
        try:
            self.page.locator('input[type=file][accept*="video"]').set_input_files(payload["video_path"], timeout=30000)
            # Preserve the official completion receipt gate while allowing
            # large HD exports enough time on the dedicated publishing route.
            upload_timeout = min(1800, max(600,
                Path(payload["video_path"]).stat().st_size / (128 * 1024)))
            receipt = self._wait_for_upload(timeout=upload_timeout)
        finally:
            self.page.remove_listener("response", self._observe_upload_finish)
        self._verified_upload_item = payload["item_id"]
        editor = self.page.locator('[contenteditable=true]')
        editor.wait_for(state="visible", timeout=90000)
        self._dismiss_editor_tour()
        caption = payload["title"] + "\n" + payload.get("caption", "") + "\n" + " ".join("#" + tag for tag in payload.get("tags", []))
        editor.fill(caption.strip())
        self.page.get_by_text("为作品添加补充说明", exact=True).locator("..").locator("input").click()
        self.page.locator(".ant-select-item-option").filter(has_text="内容为AI生成").click()
        cover = self.set_cover(payload)
        location = self.set_publication_location(payload)
        download = self.set_download_permission(payload)
        self.publication_control(payload, payload)
        return {"status": "prepared", "uploaded": True, "upload_evidence": receipt, "ai_disclosure": "内容为AI生成",
                "download_permission_evidence": download,
                "location_evidence": location, "cover_evidence": cover,
                "message": "视频、文案、封面及AI声明已准备，已核验禁止下载，等待定时提交"}

    def publication_control(self, payload, prepared):
        if (not getattr(self, "_upload_receipt", None)
                or getattr(self, "_verified_upload_item", None) != payload["item_id"]):
            raise ValueError("未取得本条视频的官方上传完成回执，未点击提交")
        address = urlsplit(self.page.url)
        if (address.scheme != "https" or address.hostname != self.portal_host
                or address.path != "/article/publish/video"):
            raise ValueError("当前不是这条作品的官方发布表单，未点击提交")
        self.require_publication_location(prepared)
        self.require_cover(prepared)
        if not self.page.locator('[contenteditable=true]').inner_text().startswith(prepared["title"]):
            raise ValueError("发布表单的文案与已准备作品不一致")
        if self.visible([self.page.locator(".ant-select-selection-item").filter(has_text="内容为AI生成")]) is None:
            raise ValueError("未核验到AI内容声明，尚未提交")
        if self.visible([self.page.get_by_text("重新上传", exact=True)]) is None:
            raise ValueError("当前发布表单已没有已上传的视频，未点击提交")
        self.require_download_permission(prepared)
        control = self.page.get_by_text("发布", exact=True)
        # Check actionability without clicking, before the connector creates a
        # submission-attempt ledger entry. An overlay is a safe preparation error.
        control.click(trial=True, timeout=5000)
        return control
