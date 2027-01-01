#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import io
import unittest
import zipfile
from unittest import mock

from tests.test_main import TestWithAdminUser, TestWithUserLogin
from tests.test_main import setUpModule as init


def setUpModule():
    init()

from webserver.handlers.base import BaseHandler  # noqa: E402
from webserver.services.data_export import (  # noqa: E402
    EXPORT_COLUMNS,
    _csv_safe,
    collect_export_data,
    render_export,
)


class TestExportParamValidation(TestWithAdminUser):
    def test_invalid_format_is_rejected(self):
        d = self.json("/api/admin/export?format=pdf")
        self.assertEqual(d["err"], "params.invalid")

    def test_missing_format_is_rejected(self):
        d = self.json("/api/admin/export")
        self.assertEqual(d["err"], "params.invalid")

    def test_unsupported_format_is_rejected(self):
        d = self.json("/api/admin/export?format=yaml")
        self.assertEqual(d["err"], "params.invalid")


class TestExportPermission(TestWithUserLogin):
    def test_regular_user_cannot_export(self):
        # TestWithUserLogin 默认以 1 号管理员登录，这里切换到普通读者 2 号。
        with mock.patch.object(BaseHandler, "user_id", return_value=2), mock.patch(
            "webserver.handlers.admin_export.collect_export_data"
        ) as collect:
            d = self.json("/api/admin/export?format=xlsx")
        self.assertEqual(d["err"], "permission.not_admin")
        # 非管理员不应进入导出流程。
        collect.assert_not_called()

    def test_visitor_cannot_export(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=None):
            d = self.json("/api/admin/export?format=xlsx")
        self.assertEqual(d["err"], "user.need_login")


class TestAdminExportFiles(TestWithAdminUser):
    def test_xlsx_export_response_headers(self):
        response = self.fetch("/api/admin/export?format=xlsx")
        self.assertEqual(response.code, 200)
        content_type = response.headers.get("Content-Type", "")
        self.assertIn("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", content_type)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertIn("attachment", response.headers.get("Content-Disposition", ""))
        self.assertIn(".xlsx", response.headers.get("Content-Disposition", ""))

    def test_csv_export_response_headers(self):
        response = self.fetch("/api/admin/export?format=csv")
        self.assertEqual(response.code, 200)
        self.assertIn("application/zip", response.headers.get("Content-Type", ""))
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")

    def test_csv_export_is_a_zip_with_one_csv_per_table(self):
        response = self.fetch("/api/admin/export?format=csv")
        archive = zipfile.ZipFile(io.BytesIO(response.body))
        names = set(archive.namelist())
        for table_name, _columns in EXPORT_COLUMNS:
            self.assertIn("%s.csv" % table_name, names)
        self.assertTrue(all(name.endswith(".csv") for name in names))

    def test_xlsx_export_has_one_sheet_per_table(self):
        from openpyxl import load_workbook

        response = self.fetch("/api/admin/export?format=xlsx")
        workbook = load_workbook(io.BytesIO(response.body))
        sheet_names = set(workbook.sheetnames)
        for table_name, _columns in EXPORT_COLUMNS:
            self.assertIn(table_name, sheet_names)


class TestDataExportRender(unittest.TestCase):
    def _data(self, username="alice"):
        data = {}
        for table_name, columns in EXPORT_COLUMNS:
            data[table_name] = []
        data["用户"] = [
            {
                "id": 1,
                "username": username,
                "name": "Alice",
                "email": "alice@example.com",
                "admin": "false",
                "active": "true",
                "permission": "",
                "create_time": "",
                "update_time": "",
            }
        ]
        return data

    def test_csv_zip_contains_utf8_files_with_column_headers(self):
        payload = render_export("csv", self._data())
        archive = zipfile.ZipFile(io.BytesIO(payload))
        self.assertIn("用户.csv", archive.namelist())
        content = archive.read("用户.csv").decode("utf-8")
        self.assertEqual(content.splitlines()[0], ",".join(dict(EXPORT_COLUMNS)["用户"]))
        self.assertIn("alice", content)

    def test_csv_formula_injection_is_defended(self):
        data = self._data(username="=cmd()")
        payload = render_export("csv", data)
        archive = zipfile.ZipFile(io.BytesIO(payload))
        content = archive.read("用户.csv").decode("utf-8")
        cells = content.splitlines()[1].split(",")
        self.assertEqual(cells[1], "'=cmd()")

    def test_csv_safe_covers_formula_prefixes(self):
        for value in ("=1", "+1", "-1", "@x", "plain"):
            if value[0] in "=+-@":
                self.assertEqual(_csv_safe(value), "'" + value)
            else:
                self.assertEqual(_csv_safe(value), value)

    def test_xlsx_export_rejects_unknown_format(self):
        with self.assertRaises(ValueError):
            render_export("pdf", {})

    def test_collect_export_data_covers_all_tables(self):
        handler = mock.Mock()
        handler.session = None
        handler.db = None
        data = collect_export_data(handler)
        self.assertEqual(list(data.keys()), [table_name for table_name, _ in EXPORT_COLUMNS])
        for table_name, columns in EXPORT_COLUMNS:
            for row in data[table_name]:
                for column in columns:
                    self.assertIn(column, row)


if __name__ == "__main__":
    unittest.main()
