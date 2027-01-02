#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Redacted admin diagnostic snapshot and support-bundle payload."""

import datetime
import json
import os

from webserver import loader
from webserver.i18n import _
from webserver.services.background_service import BackgroundService
from webserver.version import VERSION


CONF = loader.get_settings()
SAFE_CONFIG_KEYS = (
    "site_title",
    "site_default_locale",
    "DEFAULT_PAGE_SIZE",
    "ALLOW_REGISTER",
    "ALLOW_GUEST_READ",
    "ALLOW_GUEST_DOWNLOAD",
    "ALLOW_GUEST_UPLOAD",
    "INVITE_MODE",
    "DEMO_MODE",
    "ENABLE_SHARE_LINK",
    "AUDIOBOOK_ENABLED",
    "AI_ENABLED",
    "SHOW_NETWORK_LIBRARY",
    "SHOW_SIDEBAR_SYS",
    "REVIEW_REQUIRES_APPROVAL",
    "ENABLE_WEBDAV_SERVICE",
    "ENABLE_KOREADER_SERVICE",
    "ENABLE_DOWNLOAD_QUOTA",
    "GLOBAL_DOWNLOAD_QUOTA",
    "ENABLE_GUEST_DOWNLOAD_QUOTA",
    "GUEST_DOWNLOAD_QUOTA",
    "META_SELECTED_SOURCES",
)
TASK_FIELDS = ("id", "service_type", "service_item", "status", "progress", "create_time", "update_time")


def _json_safe(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return None


def redacted_config(conf=None):
    conf = CONF if conf is None else conf
    values = {}
    for key in SAFE_CONFIG_KEYS:
        if key in conf:
            safe = _json_safe(conf.get(key))
            if safe is not None:
                values[key] = safe
    redacted = sorted(key for key in conf if key not in values)
    return {
        "values": values,
        "redacted_key_count": len(redacted),
        "redacted_keys": redacted[:40],
    }


def startup_status(status_dir=None):
    directory = status_dir or os.environ.get("TALEBOOK_STATUS_DIR") or "/var/www/talebook/status"
    path = os.path.join(directory, "status.json")
    if not os.path.isfile(path):
        return {"available": False, "phase": "unknown", "steps": []}
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError):
        return {"available": False, "phase": "unknown", "steps": []}
    if not isinstance(data, dict):
        return {"available": False, "phase": "unknown", "steps": []}
    steps = []
    for step in data.get("steps") or []:
        if not isinstance(step, dict):
            continue
        steps.append(
            {
                "name": str(step.get("name") or ""),
                "status": str(step.get("status") or ""),
                "code": None if step.get("code") is None else str(step.get("code")),
            }
        )
    return {
        "available": True,
        "phase": str(data.get("phase") or "unknown"),
        "updated_at": str(data.get("updated_at") or ""),
        "steps": steps,
    }


def _index_status(cache):
    if cache is None:
        return {"available": False, "book_count": 0}
    try:
        book_count = int(cache.all_book_ids(type=len))
    except TypeError:
        try:
            book_count = len(cache.all_book_ids())
        except Exception:
            return {"available": False, "book_count": 0}
    except Exception:
        return {"available": False, "book_count": 0}
    return {"available": True, "book_count": book_count}


def _task_status(tasks=None):
    if tasks is None:
        try:
            tasks = BackgroundService().get_running_tasks(limit=20)
        except Exception:
            tasks = []
    items = []
    for task in tasks or []:
        if not isinstance(task, dict):
            continue
        items.append({field: _json_safe(task.get(field)) for field in TASK_FIELDS})
    return {"running_count": len(items), "items": items}


def build_diagnostics(cache=None, status_dir=None, conf=None, tasks=None):
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "schema_version": 1,
        "generated_at": now,
        "version": VERSION,
        "startup": startup_status(status_dir),
        "config": redacted_config(conf),
        "index": _index_status(cache),
        "tasks": _task_status(tasks),
        "notes": [_("支持包仅包含白名单配置与状态摘要，不包含密钥、令牌、密码、邮箱或文件内容")],
    }


def export_json(diagnostics):
    return json.dumps(diagnostics, ensure_ascii=False, indent=2, sort_keys=True)
