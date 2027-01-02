#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
# Contains code adapted from PoxenStudio/MyBooks (https://github.com/PoxenStudio/mybooks).
# Copyright (c) 2025, PoxenStudio. Licensed under the BSD 2-Clause License; see LICENSE.
"""KOReader 设备推送插件。

KOReader 设备（如刷机 Kindle）常驻 FileBrowser，其 WiFi 接收接口就是 FileBrowser
的 tus 上传接口：
1. POST /api/login（用户名密码留空即可免密登录，响应正文即 token）；
2. POST /api/tus/mnt/us/documents/<filename>?override=true 创建上传；
3. PATCH /api/tus/mnt/us/documents/<filename> 写入文件内容。

本插件仅推送 EPUB，设备地址使用用户的个人设备配置。
"""

from urllib.parse import quote

import requests

from .base import BaseUploader, DevicePushProvider, _manifest


MAX_RESPONSE_TEXT = 2000


class KoreaderUploader(BaseUploader):
    REMOTE_DIR = "mnt/us/documents"

    def _check_file(self):
        if not self.file_path.exists():
            raise FileNotFoundError(f"File not found: {self.file_path}")
        if self.file_extension != ".epub":
            raise ValueError("KOReader only supports EPUB files")

    def default_port(self):
        return 80

    def get_upload_url(self, base_url):
        base = base_url.rstrip("/")
        return f"{base}/api/tus/{self.REMOTE_DIR}/{quote(self.filename, safe='')}"

    def _login(self, base_url):
        try:
            response = self.post(
                f"{base_url}/api/login",
                json={"username": "", "password": "", "recaptcha": ""},
                headers={"Accept": "*/*", "Content-Type": "application/json"},
                timeout=self.timeout,
            )
            if response.ok and response.text.strip():
                return response.text.strip()
        except requests.exceptions.RequestException:
            pass
        return None

    def _sanitize(self, result, token):
        if not isinstance(result, dict):
            return result
        text = result.get("response_text")
        if isinstance(text, str):
            if token:
                text = text.replace(token, "***")
            result["response_text"] = text[:MAX_RESPONSE_TEXT]
        message = result.get("message")
        if isinstance(message, str) and token:
            result["message"] = message.replace(token, "***")
        return result

    def upload(self, server_url):
        token = None
        try:
            base_url = server_url.rstrip("/")
            file_size = self.file_path.stat().st_size

            token = self._login(base_url)
            auth_headers = {}
            cookies = {}
            if token:
                auth_headers["X-Auth"] = token
                cookies["auth"] = token

            file_url = self.get_upload_url(base_url)
            create_response = self.post(
                f"{file_url}?override=true",
                headers={
                    "Accept": "*/*",
                    "Content-Length": "0",
                    "Tus-Resumable": "1.0.0",
                    "Upload-Length": str(file_size),
                    **auth_headers,
                },
                cookies=cookies or None,
                timeout=self.timeout,
            )
            create_response.raise_for_status()

            with open(self.file_path, "rb") as file:
                patch_response = self.patch(
                    file_url,
                    data=file,
                    headers={
                        "Accept": "*/*",
                        "Content-Type": "application/offset+octet-stream",
                        "Tus-Resumable": "1.0.0",
                        "Upload-Offset": "0",
                        **auth_headers,
                    },
                    cookies=cookies or None,
                    timeout=self.timeout,
                )
            patch_response.raise_for_status()

            try:
                return {"success": True, "data": patch_response.json()}
            except Exception:
                return {"success": True, "data": patch_response.text}
        except Exception as exc:
            return self._sanitize(self.handle_exception(exc, server_url), token)


class KoreaderProvider(DevicePushProvider):
    def __init__(self):
        super().__init__(
            _manifest(
                "talebook.push.koreader",
                "KOReader",
                "把 EPUB 书籍发送到 KOReader 设备的文档目录",
                "mdi-book-open-page-variant-outline",
                homepage="https://github.com/koreader/koreader",
            ),
            KoreaderUploader,
        )


PROVIDER = KoreaderProvider()
