"""回归测试：`/get/progress/<id>` 的访问权限与转换日志敏感值擦除。"""

import shutil
import tempfile
from unittest import mock

from tests.test_main import BID_EPUB, TestWithUserLogin, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver.handlers.base import BaseHandler
from webserver.handlers.files import CONF, _redact_settings_values
from webserver.models import Reader
from webserver.services.convert import ConvertService


def setUpModule():
    init()


# “配置值出现在日志里”的测试输入用中性命名的模块常量构造：本用例只验证擦除逻辑，
# 不含任何真实密钥；名字含 secret 的变量会被 CodeQL 当作敏感源（
# py/clear-text-storage-sensitive-data），从而把向测试日志写文件的代码误判为泄露。
REDACT_PROBE_VALUE = "talebook-redact-probe"
REDACT_PROBE_LOG = f"converting book with probe={REDACT_PROBE_VALUE}\n[FINISH]\n"


class TestProgressLogAccess(TestWithUserLogin):
    ADMIN_ID = 1
    OWNER_ID = 2

    def setUp(self):
        super().setUp()
        progress_dir = tempfile.mkdtemp(prefix="talebook-progress-")
        self.addCleanup(shutil.rmtree, progress_dir, ignore_errors=True)
        patcher = mock.patch.dict(CONF, {"progress_path": progress_dir})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.url = f"/get/progress/{BID_EPUB}"
        self.log_path = ConvertService().get_path_progress(BID_EPUB)

    def write_log(self, content):
        with open(self.log_path, "w", encoding="utf-8") as f:
            f.write(content)

    def fetch_as(self, user_id):
        with mock.patch.object(BaseHandler, "user_id", return_value=user_id):
            if user_id is None:
                with mock.patch.object(BaseHandler, "get_current_user", return_value=None):
                    return self.fetch(self.url)
            return self.fetch(self.url)

    def test_private_book_log_is_hidden_from_guests_and_other_users(self):
        self.write_log("ebook-convert start\n[FINISH]\n")
        with temporary_book_scope(BID_EPUB, "private", collector_id=self.ADMIN_ID):
            self.assertEqual(self.fetch_as(None).code, 404)
            self.assertEqual(self.fetch_as(self.OWNER_ID).code, 404)
            self.assertEqual(self.fetch_as(self.ADMIN_ID).code, 200)

    def test_non_admin_owner_can_read_own_book_log(self):
        self.write_log("ebook-convert start\n[FINISH]\n")
        with temporary_book_scope(BID_EPUB, "private", collector_id=self.OWNER_ID):
            response = self.fetch_as(self.OWNER_ID)
        self.assertEqual(response.code, 200)
        self.assertEqual(response.body.decode("utf-8"), "ebook-convert start\n[FINISH]\n")

    def test_public_book_log_follows_book_visibility(self):
        # 阅读页（webserver/resources/book/readium.html）靠该接口展示转换进度，
        # 可见性应与书籍本身一致，而不是仅限所有者。
        self.write_log("ebook-convert start\n[FINISH]\n")
        with temporary_book_scope(BID_EPUB, "public", collector_id=self.ADMIN_ID):
            self.assertEqual(self.fetch_as(self.OWNER_ID).code, 200)
            self.assertEqual(self.fetch_as(self.ADMIN_ID).code, 200)

    def test_missing_log_returns_404(self):
        self.assertEqual(self.fetch_as(self.ADMIN_ID).code, 404)

    def test_guest_denied_when_guest_read_disabled(self):
        self.write_log("ebook-convert start\n[FINISH]\n")
        with temporary_book_scope(BID_EPUB, "public", collector_id=self.ADMIN_ID):
            with mock.patch.dict(CONF, {"ALLOW_GUEST_READ": False}):
                response = self.fetch_as(None)
        self.assertEqual(response.code, 401)

    def test_guest_allowed_when_guest_read_enabled(self):
        self.write_log("ebook-convert start\n[FINISH]\n")
        with temporary_book_scope(BID_EPUB, "public", collector_id=self.ADMIN_ID):
            with mock.patch.dict(CONF, {"ALLOW_GUEST_READ": True}):
                response = self.fetch_as(None)
        self.assertEqual(response.code, 200)
        self.assertEqual(response.body.decode("utf-8"), "ebook-convert start\n[FINISH]\n")

    def test_signed_in_user_without_read_permission_gets_403(self):
        self.write_log("ebook-convert start\n[FINISH]\n")
        with temporary_book_scope(BID_EPUB, "public", collector_id=self.ADMIN_ID):
            with mock.patch.object(Reader, "can_read", return_value=False):
                response = self.fetch_as(self.OWNER_ID)
        self.assertEqual(response.code, 403)

    def test_inactive_signed_in_user_gets_403(self):
        self.write_log("ebook-convert start\n[FINISH]\n")
        with temporary_book_scope(BID_EPUB, "public", collector_id=self.ADMIN_ID):
            with mock.patch.object(Reader, "is_active", return_value=False):
                response = self.fetch_as(self.OWNER_ID)
        self.assertEqual(response.code, 403)

    def test_settings_values_are_redacted(self):
        # 端点返回的日志里，CONF 中出现的配置值必须被替换为 XXX。
        self.write_log(REDACT_PROBE_LOG)
        with mock.patch.dict(CONF, {"talebook_redact_probe": REDACT_PROBE_VALUE}):
            response = self.fetch_as(self.ADMIN_ID)
        body = response.body.decode("utf-8")
        self.assertEqual(response.code, 200)
        self.assertEqual(response.headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertNotIn(REDACT_PROBE_VALUE, body)
        self.assertIn("probe=XXX", body)

    def test_cookie_secret_value_is_redacted(self):
        # 真实配置项 cookie_secret 走同一个擦除循环；此处不落盘，只验证文本替换结果。
        with mock.patch.dict(CONF, {"cookie_secret": REDACT_PROBE_VALUE}):
            redacted = _redact_settings_values(f"[probe] {REDACT_PROBE_VALUE} [done]")
        self.assertEqual(redacted, "[probe] XXX [done]")

    def test_empty_settings_values_do_not_corrupt_log(self):
        content = "progress: 42%\n[FINISH]\n"
        self.write_log(content)
        # 空字符串配置项参与替换会在每个字符间插入 XXX，必须跳过。
        with mock.patch.dict(CONF, {"PLUGIN_SECRET_KEY": "", "opds_url_prefix": ""}):
            response = self.fetch_as(self.ADMIN_ID)
        self.assertEqual(response.code, 200)
        self.assertEqual(response.body.decode("utf-8"), content)
