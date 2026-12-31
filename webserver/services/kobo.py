"""Kobo Sync storage and protocol service for Talebook."""

import copy
import datetime
import os
import secrets
import threading
import unicodedata
import uuid
import zipfile
from urllib.parse import unquote

from lxml import etree
from sqlalchemy.exc import IntegrityError

from webserver import kobo, loader
from webserver.models import (
    Annotation,
    AnnotationSource,
    Item,
    KoboDevice,
    KoboReadingState,
    KoboSyncedBook,
    KoboToken,
    Reader,
    ReadingState,
)


CONF = loader.get_settings()
DB_LOCK = threading.Lock()
MIN_TIME = datetime.datetime(1970, 1, 1)
CONFLICT_RETRIES = 1


class KoboDeviceConflict(Exception):
    """Raised when a Kobo device id is already registered to another reader."""


def _reader_name(reader):
    value = getattr(reader, "name", "") or getattr(reader, "username", "") or "Reader %s" % getattr(reader, "id", "")
    return str(value)[:255]


def _normalized_quote_parts(value):
    normalized = []
    offsets = []
    for index, character in enumerate(str(value or "")):
        converted = unicodedata.normalize("NFKC", character).casefold()
        for output in converted:
            if output.isalnum():
                normalized.append(output)
                offsets.append(index)
    return "".join(normalized), offsets


def _element_xpath(element):
    parts = []
    node = element
    while node is not None and node.getparent() is not None:
        tag = etree.QName(node).localname if isinstance(node.tag, str) else "node"
        siblings = [child for child in node.getparent() if isinstance(child.tag, str) and etree.QName(child).localname == tag]
        index = siblings.index(node) + 1
        parts.append("%s[%d]" % (tag, index))
        node = node.getparent()
    parts.reverse()
    return "/" + "/".join(parts) if parts else "/"


class KoboService:
    def __init__(self, session, calibre_db, cache):
        self.session = session
        self.db = calibre_db
        self.cache = cache

    # ------------------------------------------------------------------
    # Tokens and devices

    def token_for_reader(self, reader_id):
        return self.session.get(KoboToken, int(reader_id))

    def ensure_token(self, reader_id):
        row = self.token_for_reader(reader_id)
        if row is not None:
            return row
        now = kobo.utc_now()
        for _ in range(8):
            token = secrets.token_hex(16)
            if self.session.query(KoboToken).filter(KoboToken.token == token).first() is None:
                row = KoboToken(reader_id=int(reader_id), token=token, create_time=now, update_time=now)
                self.session.add(row)
                try:
                    self.session.flush()
                except IntegrityError:
                    self.session.rollback()
                    existing = self.token_for_reader(reader_id)
                    if existing is not None:
                        return existing
                    continue
                return row
        raise RuntimeError("could not allocate Kobo token")

    def revoke_token(self, reader_id):
        reader_id = int(reader_id)
        self.session.query(KoboToken).filter(KoboToken.reader_id == reader_id).delete(synchronize_session=False)
        self.session.query(KoboDevice).filter(KoboDevice.reader_id == reader_id).delete(synchronize_session=False)
        self.session.query(KoboSyncedBook).filter(KoboSyncedBook.reader_id == reader_id).delete(synchronize_session=False)

    def reader_for_token(self, token):
        if not isinstance(token, str) or not token:
            return None
        row = self.session.query(KoboToken).filter(KoboToken.token == token).first()
        if row is None:
            return None
        reader = self.session.get(Reader, row.reader_id)
        if reader is None or not reader.can_login() or not reader.is_active():
            return None
        return reader

    @staticmethod
    def _device_id(headers):
        value = (headers.get("X-Kobo-Deviceid") or headers.get("X-Kobo-DeviceId") or "").strip()
        if not value or len(value) > 128:
            return None
        return value

    @staticmethod
    def _device_model(headers):
        value = (headers.get("X-Kobo-Devicemodel") or headers.get("X-Kobo-DeviceModel") or "").strip()
        return value[:128]

    def _device_row(self, device_id):
        return self.session.query(KoboDevice).filter(KoboDevice.device_id == device_id).first()

    def remember_device(self, reader, headers):
        device_id = self._device_id(headers)
        if not device_id:
            return None
        reader_id = int(reader.id)
        now = kobo.utc_now()
        model = self._device_model(headers)
        for attempt in range(CONFLICT_RETRIES + 1):
            row = self._device_row(device_id)
            if row is None:
                row = KoboDevice(
                    reader_id=reader_id,
                    device_id=device_id,
                    model=model,
                    create_time=now,
                    last_seen_time=now,
                )
                self.session.add(row)
                try:
                    self.session.flush()
                except IntegrityError:
                    self.session.rollback()
                    row = self._device_row(device_id)
                    if row is None:
                        if attempt >= CONFLICT_RETRIES:
                            raise
                        continue
            if int(row.reader_id) != reader_id:
                raise KoboDeviceConflict(device_id)
            row.model = model or row.model
            row.last_seen_time = now
            return row
        return None

    def device_key(self, headers):
        return self._device_id(headers) or "default"

    @staticmethod
    def _bearer_token(headers):
        value = (headers.get("Authorization") or "").strip()
        if value.lower().startswith("bearer "):
            return value[7:].strip()
        return ""

    def reader_for_reading_services(self, headers):
        """Reading Services authenticate only with the server-issued Bearer credential.

        The device id is a data-partition and ownership hint, never a credential: when it
        is present and registered it must belong to the same reader as the Bearer token.
        """
        token = self._bearer_token(headers)
        if not token:
            return None
        token_reader = self.reader_for_token(token)
        if token_reader is None:
            return None
        device_id = self._device_id(headers)
        if device_id:
            device = self.session.query(KoboDevice).filter(KoboDevice.device_id == device_id).first()
            if device is not None and int(device.reader_id) != int(token_reader.id):
                return None
        return token_reader

    # ------------------------------------------------------------------
    # Book access and metadata

    def _private_book_ids(self, reader):
        if reader.is_admin():
            return set()
        return {
            item.book_id
            for item in self.session.query(Item)
            .filter(Item.scope == "private", Item.collector_id.is_distinct_from(reader.id))
            .all()
        }

    def can_view_book(self, reader, book_id):
        if reader.is_admin():
            return True
        item = self.session.get(Item, int(book_id))
        return not item or item.scope != "private" or item.collector_id == reader.id

    def _kobo_format_ids(self):
        with DB_LOCK:
            rows = self.cache.backend.conn.get("SELECT DISTINCT book FROM data WHERE upper(format) IN ('EPUB', 'KEPUB')")
        return {int(row[0]) for row in rows}

    def _book_records(self, ids):
        if not ids:
            return {}
        ordered = sorted({int(book_id) for book_id in ids})
        records = {}
        for offset in range(0, len(ordered), 500):
            chunk = ordered[offset : offset + 500]
            for record in self.db.get_data_as_dict(ids=chunk):
                records[int(record["id"])] = record
        return records

    @staticmethod
    def _available_formats(book):
        formats = book.get("available_formats") or []
        if isinstance(formats, str):
            formats = formats.split(",")
        return {str(value).strip().upper() for value in formats if str(value).strip()}

    def eligible_books(self, reader):
        ids = self._kobo_format_ids()
        if not ids:
            return {}
        ids -= self._private_book_ids(reader)
        books = {}
        for book_id, record in self._book_records(ids).items():
            formats = self._available_formats(record)
            if "EPUB" in formats or "KEPUB" in formats:
                if kobo.compact_uuid(record.get("uuid")):
                    books[book_id] = record
        return books

    def book_by_id(self, reader, book_id, require_epub=False):
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return None
        if not self.can_view_book(reader, book_id):
            return None
        record = self._book_records({book_id}).get(book_id)
        if record is None:
            return None
        if require_epub:
            formats = self._available_formats(record)
            if "EPUB" not in formats and "KEPUB" not in formats:
                return None
        return record

    def book_by_uuid(self, reader, value, require_epub=False):
        compact = kobo.compact_uuid(value)
        if not compact:
            return None
        with DB_LOCK:
            rows = self.cache.backend.conn.get(
                "SELECT id FROM books WHERE replace(lower(uuid), '-', '') = ?",
                (compact,),
            )
        if not rows:
            return None
        return self.book_by_id(reader, rows[0][0], require_epub=require_epub)

    @staticmethod
    def _book_times(book):
        created = kobo.to_naive_utc(book.get("timestamp")) or MIN_TIME
        modified = kobo.to_naive_utc(book.get("last_modified")) or created
        return created, modified

    def _description(self, book):
        raw = str(book.get("comments") or "")
        if not raw:
            return ""
        try:
            from calibre.library.comments import comments_to_html

            return comments_to_html(raw)
        except Exception:
            return raw

    @staticmethod
    def _authors(book):
        authors = book.get("authors") or []
        if isinstance(authors, str):
            authors = [authors]
        return [str(value) for value in authors if str(value).strip()]

    def book_entitlement(self, book, removed_at=None, snapshot_uuid="", snapshot_title=""):
        if removed_at is not None:
            uuid_value = kobo.dashed_uuid(snapshot_uuid)
            created = modified = kobo.to_naive_utc(removed_at) or kobo.utc_now()
            return {
                "Accessibility": "Full",
                "ActivePeriod": {"From": kobo.kobo_timestamp(created)},
                "Created": kobo.kobo_timestamp(created),
                "CrossRevisionId": uuid_value,
                "Id": uuid_value,
                "IsHiddenFromArchive": False,
                "IsLocked": False,
                "IsRemoved": True,
                "LastModified": kobo.kobo_timestamp(modified),
                "OriginCategory": "Imported",
                "RevisionId": uuid_value,
                "Status": "Deleted",
            }
        created, modified = self._book_times(book)
        uuid_value = kobo.dashed_uuid(book.get("uuid"))
        return {
            "Accessibility": "Full",
            "ActivePeriod": {"From": kobo.kobo_timestamp(created)},
            "Created": kobo.kobo_timestamp(created),
            "CrossRevisionId": uuid_value,
            "Id": uuid_value,
            "IsHiddenFromArchive": False,
            "IsLocked": False,
            "IsRemoved": False,
            "LastModified": kobo.kobo_timestamp(modified),
            "OriginCategory": "Imported",
            "RevisionId": uuid_value,
            "Status": "Active",
        }

    def book_metadata(self, book, base_url):
        uuid_value = kobo.dashed_uuid(book.get("uuid"))
        created, modified = self._book_times(book)
        formats = self._available_formats(book)
        download_format = "KEPUB" if "KEPUB" in formats else "EPUB"
        path = book.get("fmt_kepub") if download_format == "KEPUB" else book.get("fmt_epub")
        if not path and book.get("fmt_epub"):
            path = book.get("fmt_epub")
            download_format = "EPUB"
        size = 0
        if path:
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
        if not size:
            try:
                size = int(book.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
        extension = "kepub.epub" if download_format == "KEPUB" else "epub"
        download_url = "%s/v1/download/%s.%s" % (base_url.rstrip("/"), uuid_value, extension)
        kobo_format = "KEPUB" if download_format == "KEPUB" else "EPUB3"
        download_urls = [
            {
                "Format": kobo_format,
                "Platform": "Generic",
                "Size": int(size or 0),
                "Url": download_url,
            }
        ]
        if download_format == "EPUB":
            download_urls.append(
                {
                    "Format": "EPUB",
                    "Platform": "Generic",
                    "Size": int(size or 0),
                    "Url": download_url,
                }
            )
        authors = self._authors(book)
        metadata = {
            "Categories": ["00000000-0000-0000-0000-000000000001"],
            "ContributorRoles": [{"Name": author} for author in authors],
            "Contributors": authors,
            "CoverImageId": uuid_value,
            "CrossRevisionId": uuid_value,
            "CurrentDisplayPrice": {"CurrencyCode": "USD", "TotalAmount": 0},
            "CurrentLoveDisplayPrice": {"TotalAmount": 0},
            "Description": self._description(book),
            "DownloadUrls": download_urls,
            "EntitlementId": uuid_value,
            "ExternalIds": [],
            "Genre": "00000000-0000-0000-0000-000000000001",
            "IsEligibleForKoboLove": False,
            "IsInternetArchive": False,
            "IsPreOrder": False,
            "IsSocialEnabled": True,
            "Language": kobo.language_code(book.get("languages") or book.get("language")),
            "LastModified": kobo.kobo_timestamp(modified),
            "PhoneticPronunciations": {},
            "PublicationDate": kobo.kobo_timestamp(kobo.to_naive_utc(book.get("pubdate")) or created),
            "Publisher": {"Imprint": "", "Name": str(book.get("publisher") or "Unknown")},
            "RevisionId": uuid_value,
            "Title": str(book.get("title") or ""),
            "WorkId": uuid_value,
        }
        series = str(book.get("series") or "").strip()
        if series:
            try:
                series_index = float(book.get("series_index") or 1.0)
            except (TypeError, ValueError):
                series_index = 1.0
            number = int(series_index) if series_index.is_integer() else round(series_index, 2)
            metadata["Series"] = {
                "Name": series,
                "Number": number,
                "NumberFloat": series_index,
                "Id": str(uuid.uuid3(uuid.NAMESPACE_DNS, series)),
            }
        return metadata

    @staticmethod
    def removed_metadata(snapshot_uuid, title):
        uuid_value = kobo.dashed_uuid(snapshot_uuid)
        return {
            "CrossRevisionId": uuid_value,
            "EntitlementId": uuid_value,
            "RevisionId": uuid_value,
            "Title": title or uuid_value,
            "WorkId": uuid_value,
        }

    # ------------------------------------------------------------------
    # Reading state

    @staticmethod
    def _clean_status_info(value, fallback_status="ReadyToRead", fallback_time=None):
        info = dict(value) if isinstance(value, dict) else {}
        status = info.get("Status")
        if status not in kobo.READ_STATE_TO_KOBO_STATUS.values():
            status = fallback_status
        info["Status"] = status
        info["LastModified"] = info.get("LastModified") or kobo.kobo_timestamp(fallback_time)
        try:
            info["TimesStartedReading"] = max(0, int(info.get("TimesStartedReading") or 0))
        except (TypeError, ValueError):
            info["TimesStartedReading"] = 0
        if info["Status"] in {"Reading", "Finished"} and info["TimesStartedReading"] == 0:
            info["TimesStartedReading"] = 1
        for key in ("LastTimeStartedReading", "LastTimeFinished"):
            if key in info and not isinstance(info[key], str):
                info.pop(key, None)
        return info

    @staticmethod
    def _clean_bookmark(value, fallback_time):
        bookmark = dict(value) if isinstance(value, dict) else {}
        bookmark["LastModified"] = bookmark.get("LastModified") or kobo.kobo_timestamp(fallback_time)
        for key in ("ProgressPercent", "ContentSourceProgressPercent"):
            cleaned = kobo.clean_percent(bookmark.get(key))
            if cleaned is None:
                bookmark.pop(key, None)
            else:
                bookmark[key] = cleaned
        location = kobo.clean_bookmark_location(bookmark.get("Location"))
        if location is None:
            bookmark.pop("Location", None)
        else:
            bookmark["Location"] = location
        return bookmark

    @staticmethod
    def _latest(*values):
        present = [kobo.to_naive_utc(value) for value in values if value is not None]
        present = [value for value in present if value is not None]
        return max(present) if present else None

    def latest_state_time(self, reader_id, book_id):
        moments = []
        row = self.session.get(KoboReadingState, (int(reader_id), int(book_id)))
        if row is not None and row.update_time is not None:
            moments.append(row.update_time)
        state = self.session.get(ReadingState, (int(book_id), int(reader_id)))
        if state is not None:
            if state.read_date is not None:
                moments.append(state.read_date)
            if state.progress_update_time is not None:
                moments.append(state.progress_update_time)
        return max(moments) if moments else None

    def current_reading_state(self, reader_id, book):
        book_id = int(book["id"])
        uuid_value = kobo.dashed_uuid(book.get("uuid"))
        created, modified = self._book_times(book)
        kobo_row = self.session.get(KoboReadingState, (int(reader_id), book_id))
        reading_state = self.session.get(ReadingState, (book_id, int(reader_id)))
        raw = copy.deepcopy(kobo_row.state) if kobo_row is not None and isinstance(kobo_row.state, dict) else {}
        kobo_update = kobo_row.update_time if kobo_row is not None else None

        raw_status = dict(raw.get("StatusInfo") or {}) if raw else {}
        raw_status_time = kobo.to_naive_utc(raw_status.get("LastModified"))
        read_state_value = reading_state.read_state if reading_state is not None else 0
        if read_state_value not in kobo.READ_STATE_TO_KOBO_STATUS:
            read_state_value = 0
        web_status_time = kobo.to_naive_utc(reading_state.read_date) if reading_state is not None else None
        if raw_status and raw_status_time and (web_status_time is None or raw_status_time >= web_status_time):
            status_info = self._clean_status_info(raw_status, fallback_time=modified)
        else:
            status_text = kobo.READ_STATE_TO_KOBO_STATUS[read_state_value]
            moment = web_status_time or modified
            status_info = self._clean_status_info(
                {
                    "Status": status_text,
                    "LastModified": kobo.kobo_timestamp(moment),
                    "TimesStartedReading": 1 if read_state_value else 0,
                },
                fallback_time=moment,
            )
            if raw_status.get("LastTimeStartedReading") and read_state_value:
                status_info["LastTimeStartedReading"] = raw_status["LastTimeStartedReading"]
            if raw_status.get("LastTimeFinished") and read_state_value == 2:
                status_info["LastTimeFinished"] = raw_status["LastTimeFinished"]
            elif read_state_value == 2:
                status_info["LastTimeFinished"] = kobo.kobo_timestamp(moment)

        raw_bookmark = dict(raw.get("CurrentBookmark") or {}) if raw else {}
        raw_bookmark_time = kobo.to_naive_utc(raw_bookmark.get("LastModified"))
        progress = reading_state.get_progress() if reading_state is not None else {}
        progress_time = kobo.to_naive_utc(reading_state.progress_update_time) if reading_state is not None else None
        use_web_progress = bool(progress_time) and (
            (kobo_update is None and raw_bookmark_time is None) or (kobo_update is not None and progress_time > kobo_update)
        )
        if use_web_progress:
            bookmark = {"LastModified": kobo.kobo_timestamp(progress_time)}
            percentage = progress.get("percentage")
            if percentage is None:
                percentage = progress.get("percent")
            cleaned_percent = kobo.clean_percent(percentage)
            if cleaned_percent is not None:
                bookmark["ProgressPercent"] = cleaned_percent
                bookmark["ContentSourceProgressPercent"] = cleaned_percent
            location = kobo.clean_bookmark_location(progress.get("kobo_location"))
            if location is not None:
                bookmark["Location"] = location
            bookmark = self._clean_bookmark(bookmark, fallback_time=progress_time)
        else:
            bookmark = self._clean_bookmark(raw_bookmark, fallback_time=modified)

        statistics = dict(raw.get("Statistics") or {}) if raw else {}
        statistics["LastModified"] = statistics.get("LastModified") or kobo.kobo_timestamp(modified)
        for key in ("SpentReadingMinutes", "RemainingTimeMinutes"):
            if key in statistics:
                try:
                    statistics[key] = max(0, int(statistics[key]))
                except (TypeError, ValueError):
                    statistics.pop(key, None)

        last_modified = self._latest(
            raw.get("LastModified") if raw else None,
            status_info.get("LastModified"),
            bookmark.get("LastModified"),
            statistics.get("LastModified"),
            modified,
        )
        priority = self._latest(raw.get("PriorityTimestamp") if raw else None, last_modified) or last_modified
        return {
            "EntitlementId": uuid_value,
            "Created": raw.get("Created") or kobo.kobo_timestamp(created),
            "LastModified": kobo.kobo_timestamp(last_modified),
            "PriorityTimestamp": kobo.kobo_timestamp(priority),
            "StatusInfo": status_info,
            "Statistics": statistics,
            "CurrentBookmark": bookmark,
        }

    @staticmethod
    def _stats_same(old, new):
        old_stats = old.get("Statistics") or {}
        new_stats = new.get("Statistics") or {}
        if not isinstance(old_stats, dict) or not isinstance(new_stats, dict):
            return False
        # LastModified is generated metadata, not a reader-visible statistics change.
        return {k: v for k, v in old_stats.items() if k != "LastModified"} == {
            k: v for k, v in new_stats.items() if k != "LastModified"
        }

    def _state_same_place(self, old, new):
        if not isinstance(old, dict):
            return False
        old_bookmark = old.get("CurrentBookmark") or {}
        new_bookmark = new.get("CurrentBookmark") or {}
        old_status = old.get("StatusInfo") or {}
        new_status = new.get("StatusInfo") or {}
        return (
            old_bookmark.get("Location") == new_bookmark.get("Location")
            and kobo.clean_percent(old_bookmark.get("ProgressPercent"))
            == kobo.clean_percent(new_bookmark.get("ProgressPercent"))
            and old_status.get("Status") == new_status.get("Status")
            and self._stats_same(old, new)
        )

    def apply_device_reading_state(self, reader, book, body, device_key):
        if not isinstance(body, dict) or not isinstance(body.get("ReadingStates"), list) or not body["ReadingStates"]:
            raise ValueError("ReadingStates is required")
        incoming = body["ReadingStates"][0]
        if not isinstance(incoming, dict):
            raise ValueError("ReadingStates entry must be an object")
        book_id = int(book["id"])
        uuid_value = kobo.dashed_uuid(book.get("uuid"))
        incoming = copy.deepcopy(incoming)
        incoming["EntitlementId"] = uuid_value
        kobo_row = self.session.get(KoboReadingState, (int(reader.id), book_id))
        previous = copy.deepcopy(kobo_row.state) if kobo_row is not None and isinstance(kobo_row.state, dict) else {}
        for part in ("Statistics", "CurrentBookmark"):
            if part not in incoming and part in previous:
                incoming[part] = previous[part]
        if "StatusInfo" not in incoming and "StatusInfo" in previous:
            incoming["StatusInfo"] = previous["StatusInfo"]
        changed = not self._state_same_place(previous, incoming)
        now = kobo.utc_now()
        state_time = now if changed or kobo_row is None else (kobo_row.update_time or now)
        incoming["LastModified"] = kobo.kobo_timestamp(state_time)
        incoming["PriorityTimestamp"] = (
            incoming.get("PriorityTimestamp") if not changed and kobo_row else kobo.kobo_timestamp(state_time)
        )
        if kobo_row is None:
            kobo_row = KoboReadingState(reader_id=int(reader.id), book_id=book_id, state=incoming, update_time=state_time)
            self.session.add(kobo_row)
        else:
            kobo_row.state = incoming
            kobo_row.update_time = state_time

        if changed or self.session.get(ReadingState, (book_id, int(reader.id))) is None:
            reading_state = self.session.get(ReadingState, (book_id, int(reader.id)))
            if reading_state is None:
                reading_state = ReadingState(book_id, int(reader.id))
                self.session.add(reading_state)
            status_info = incoming.get("StatusInfo") if isinstance(incoming.get("StatusInfo"), dict) else {}
            status = kobo.KOSYNC_STATUS_TO_READ_STATE.get(status_info.get("Status"))
            if status is not None:
                status_time = kobo.to_naive_utc(status_info.get("LastModified")) or state_time
                if reading_state.read_state != status:
                    reading_state.read_state = status
                    reading_state.read_date = status_time
                elif reading_state.read_date is None:
                    reading_state.read_date = status_time
            bookmark = incoming.get("CurrentBookmark") if isinstance(incoming.get("CurrentBookmark"), dict) else {}
            if bookmark:
                progress = dict(reading_state.get_progress() or {})
                candidate = dict(progress)
                percentage = kobo.clean_percent(bookmark.get("ProgressPercent"))
                if percentage is not None:
                    candidate["percentage"] = percentage
                location = kobo.clean_bookmark_location(bookmark.get("Location"))
                if location is not None:
                    candidate["kobo_location"] = location
                if candidate != progress:
                    reading_state.progress = candidate
                    reading_state.progress_update_time = state_time
                elif reading_state.progress_update_time is None and (percentage is not None or location is not None):
                    reading_state.progress_update_time = state_time
        if changed:
            synced = (
                self.session.query(KoboSyncedBook)
                .filter(
                    KoboSyncedBook.reader_id == int(reader.id),
                    KoboSyncedBook.device_key == device_key,
                    KoboSyncedBook.book_id == book_id,
                )
                .first()
            )
            if synced is not None:
                synced.state_sent_time = state_time
        return {
            "RequestResult": "Success",
            "UpdateResults": [
                {
                    "EntitlementId": uuid_value,
                    "CurrentBookmarkResult": {"Result": "Success"},
                    "StatisticsResult": {"Result": "Success"},
                    "StatusInfoResult": {"Result": "Success"},
                    "LastModified": kobo.kobo_timestamp(state_time),
                    "PriorityTimestamp": kobo.kobo_timestamp(state_time),
                }
            ],
        }

    @staticmethod
    def state_ack_for_uuid(value):
        uuid_value = kobo.dashed_uuid(value)
        return {
            "RequestResult": "Success",
            "UpdateResults": [
                {
                    "EntitlementId": uuid_value,
                    "CurrentBookmarkResult": {"Result": "Success"},
                    "StatisticsResult": {"Result": "Success"},
                    "StatusInfoResult": {"Result": "Success"},
                }
            ],
        }

    # ------------------------------------------------------------------
    # Library sync

    def _rows_by_book(self, reader_id, device_key):
        rows = (
            self.session.query(KoboSyncedBook)
            .filter(KoboSyncedBook.reader_id == int(reader_id), KoboSyncedBook.device_key == device_key)
            .all()
        )
        return {row.book_id: row for row in rows}

    def _upsert_synced_row(self, rows, reader_id, device_key, book, now):
        created, modified = self._book_times(book)
        book_id = int(book["id"])
        row = rows.get(book_id)
        if row is None:
            row = KoboSyncedBook(
                reader_id=int(reader_id),
                device_key=device_key,
                book_id=book_id,
                book_uuid=kobo.dashed_uuid(book.get("uuid")),
                title=str(book.get("title") or "")[:500],
                last_modified=modified,
                sent_time=now,
                removed_at=None,
                dismissed=False,
            )
            self.session.add(row)
            rows[book_id] = row
        else:
            row.book_uuid = kobo.dashed_uuid(book.get("uuid"))
            row.title = str(book.get("title") or "")[:500]
            row.last_modified = modified
            row.sent_time = now
            row.removed_at = None
        return row

    def sync_library(self, reader, device_key, token_valid, base_url):
        for attempt in range(CONFLICT_RETRIES + 1):
            try:
                return self._sync_library(reader, device_key, token_valid, base_url)
            except IntegrityError:
                self.session.rollback()
                if attempt >= CONFLICT_RETRIES:
                    raise
        raise RuntimeError("sync_library retry exhausted")

    def _sync_library(self, reader, device_key, token_valid, base_url):
        rows = self._rows_by_book(reader.id, device_key)
        if not token_valid:
            for row in list(rows.values()):
                self.session.delete(row)
            self.session.flush()
            rows = {}
        books = self.eligible_books(reader)
        now = kobo.utc_now()

        for book_id, row in rows.items():
            if row.dismissed:
                continue
            if book_id not in books and row.removed_at is None:
                row.removed_at = now

        new_books = []
        changed_books = []
        removed_rows = []
        for book_id in sorted(books):
            row = rows.get(book_id)
            if row is None:
                new_books.append(books[book_id])
                continue
            if row.dismissed:
                continue
            _, modified = self._book_times(books[book_id])
            if row.removed_at is not None or row.last_modified is None or modified > row.last_modified:
                changed_books.append(books[book_id])
        for row in sorted(rows.values(), key=lambda item: (item.removed_at or MIN_TIME, item.book_id)):
            if row.removed_at is not None and not row.dismissed:
                removed_rows.append(row)

        items = []
        budget = kobo.SYNC_BATCH_SIZE
        more = False
        sent_book_ids = set()

        for book in new_books:
            if budget <= 0:
                more = True
                break
            book_id = int(book["id"])
            state_ts = self.latest_state_time(reader.id, book_id)
            state = self.current_reading_state(reader.id, book)
            entitlement = {
                "BookEntitlement": self.book_entitlement(book),
                "BookMetadata": self.book_metadata(book, base_url),
                "ReadingState": state,
            }
            items.append({"NewEntitlement": entitlement})
            row = self._upsert_synced_row(rows, reader.id, device_key, book, now)
            row.state_sent_time = state_ts
            sent_book_ids.add(book_id)
            budget -= 1

        for book in changed_books:
            if budget <= 0:
                more = True
                break
            book_id = int(book["id"])
            if book_id in sent_book_ids:
                continue
            state_ts = self.latest_state_time(reader.id, book_id)
            state = self.current_reading_state(reader.id, book)
            entitlement = {
                "BookEntitlement": self.book_entitlement(book),
                "BookMetadata": self.book_metadata(book, base_url),
                "ReadingState": state,
            }
            items.append({"ChangedEntitlement": entitlement})
            row = self._upsert_synced_row(rows, reader.id, device_key, book, now)
            row.state_sent_time = state_ts
            sent_book_ids.add(book_id)
            budget -= 1

        for row in removed_rows:
            if budget <= 0:
                more = True
                break
            entitlement = {
                "BookEntitlement": self.book_entitlement(
                    {}, removed_at=row.removed_at, snapshot_uuid=row.book_uuid, snapshot_title=row.title
                ),
                "BookMetadata": self.removed_metadata(row.book_uuid, row.title),
            }
            items.append({"ChangedEntitlement": entitlement})
            sent_book_ids.add(row.book_id)
            self.session.delete(row)
            rows.pop(row.book_id, None)
            budget -= 1

        state_candidates = []
        for row in rows.values():
            if row.dismissed or row.removed_at is not None or row.book_id not in books or row.book_id in sent_book_ids:
                continue
            state_ts = self.latest_state_time(reader.id, row.book_id)
            if state_ts is None:
                continue
            if row.state_sent_time is None or state_ts > row.state_sent_time:
                state_candidates.append((state_ts, row.book_id, row))
        state_candidates.sort(key=lambda item: (item[0], item[1]))
        for state_ts, book_id, row in state_candidates:
            if budget <= 0:
                more = True
                break
            state = self.current_reading_state(reader.id, books[book_id])
            items.append({"ChangedReadingState": {"ReadingState": state}})
            row.state_sent_time = state_ts
            row.sent_time = now
            budget -= 1

        self.session.flush()
        return items, more

    def mark_book_dismissed(self, reader, book_id, device_key):
        for attempt in range(CONFLICT_RETRIES + 1):
            try:
                return self._mark_book_dismissed(reader, book_id, device_key)
            except IntegrityError:
                self.session.rollback()
                if attempt >= CONFLICT_RETRIES:
                    raise
        raise RuntimeError("mark_book_dismissed retry exhausted")

    def _mark_book_dismissed(self, reader, book_id, device_key):
        now = kobo.utc_now()
        book = self.book_by_id(reader, book_id)
        rows = self._rows_by_book(reader.id, device_key)
        row = rows.get(int(book_id))
        if row is None:
            row = KoboSyncedBook(
                reader_id=int(reader.id),
                device_key=device_key,
                book_id=int(book_id),
                book_uuid=kobo.dashed_uuid((book or {}).get("uuid") or ""),
                title=str((book or {}).get("title") or "")[:500],
                last_modified=None,
                sent_time=now,
                removed_at=now,
                dismissed=True,
            )
            self.session.add(row)
        else:
            row.dismissed = True
            row.removed_at = now
            row.sent_time = now

    # ------------------------------------------------------------------
    # Annotations

    @staticmethod
    def connection_id(reader_id):
        return "kobo:%d" % int(reader_id)

    def _source_map(self, reader_id, annotation_ids):
        if not annotation_ids:
            return {}
        rows = (
            self.session.query(AnnotationSource)
            .filter(
                AnnotationSource.source_name == kobo.KOBO_SOURCE_NAME,
                AnnotationSource.source_connection_id == self.connection_id(reader_id),
                AnnotationSource.annotation_id.in_(list(annotation_ids)),
            )
            .all()
        )
        return {row.annotation_id: row for row in rows}

    def _source_by_kobo_id(self, reader_id, kobo_id):
        return (
            self.session.query(AnnotationSource)
            .filter(
                AnnotationSource.source_name == kobo.KOBO_SOURCE_NAME,
                AnnotationSource.source_connection_id == self.connection_id(reader_id),
                AnnotationSource.source_annotation_id == str(kobo_id),
            )
            .first()
        )

    def _epub_path(self, book_id):
        for fmt in ("EPUB", "KEPUB"):
            try:
                path = self.db.format_abspath(int(book_id), fmt, index_is_id=True)
            except Exception:
                path = None
            if path and os.path.isfile(path):
                return path
        return None

    @staticmethod
    def _chapter_documents(archive):
        container = etree.fromstring(archive.read("META-INF/container.xml"))
        rootfiles = container.xpath("//*[local-name()='rootfile']/@full-path")
        if not rootfiles:
            return []
        opf_path = rootfiles[0]
        opf = etree.fromstring(archive.read(opf_path))
        manifest = {}
        for item in opf.xpath("//*[local-name()='manifest']/*[local-name()='item']"):
            href = item.get("href") or ""
            base_dir = opf_path.rsplit("/", 1)[0] if "/" in opf_path else ""
            path = (base_dir + "/" + unquote(href)) if base_dir else unquote(href)
            manifest[item.get("id")] = path.lstrip("/")
        documents = []
        for itemref in opf.xpath("//*[local-name()='spine']/*[local-name()='itemref']"):
            path = manifest.get(itemref.get("idref"))
            if path:
                documents.append(path)
        return documents

    def _derive_location(self, annotation, book):
        quote = str(annotation.quote_text or "")
        path = self._epub_path(book["id"])
        if not quote or not path:
            return None
        normalized_quote, _ = _normalized_quote_parts(quote)
        if not normalized_quote:
            return None
        try:
            with zipfile.ZipFile(path) as archive:
                documents = self._chapter_documents(archive)
                if not documents:
                    return None
                chapter_texts = []
                total_chars = 0
                parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
                for doc_path in documents:
                    try:
                        data = archive.read(doc_path)
                    except KeyError:
                        continue
                    try:
                        root = etree.fromstring(data, parser)
                    except etree.XMLSyntaxError:
                        continue
                    nodes = []
                    chars = 0
                    for text_node in root.xpath("//text()"):
                        if not getattr(text_node, "getparent", None):
                            continue
                        raw = str(text_node)
                        normalized, offsets = _normalized_quote_parts(raw)
                        if normalized:
                            parent = text_node.getparent()
                            nodes.append((normalized, offsets, raw, parent))
                            chars += len(normalized)
                    chapter_texts.append((doc_path, nodes, chars))
                    total_chars += chars
                if total_chars == 0:
                    return None
                chars_before = 0
                for doc_path, nodes, chars in chapter_texts:
                    for normalized, offsets, raw, parent in nodes:
                        start = normalized.find(normalized_quote)
                        if start < 0:
                            continue
                        start_char = offsets[start]
                        end_char = offsets[start + len(normalized_quote) - 1] + 1
                        parent_id = ""
                        if parent is not None and isinstance(parent.tag, str):
                            parent_id = parent.get("id") or ""
                        if parent_id.startswith("kobo."):
                            path_text = "span#" + parent_id.replace(".", "\\.")
                        else:
                            path_text = _element_xpath(parent) if parent is not None else "/"
                        chapter_title = str(annotation.chapter or "").strip() or doc_path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                        progress = (chars_before + start_char) / float(total_chars) if total_chars else 0.0
                        return {
                            "span": {
                                "chapterFilename": doc_path,
                                "chapterTitle": chapter_title[:500],
                                "chapterProgress": max(0.0, min(1.0, progress)),
                                "startPath": path_text,
                                "startChar": int(start_char),
                                "endPath": path_text,
                                "endChar": int(end_char),
                            }
                        }
                    chars_before += chars
        except (KeyError, OSError, ValueError, zipfile.BadZipFile, etree.XMLSyntaxError):
            return None
        return None

    def _annotation_payload(self, annotation, source, location):
        kind = kobo.kobo_annotation_type(annotation.annotation_type, annotation.content)
        text = "" if kind == "dogear" else str(annotation.quote_text or "")
        note = str(annotation.content or "")
        color_internal = kobo.normalize_color(annotation.color)
        chapter = str(annotation.chapter or "") or kobo.chapter_from_location(location)
        raw_hash = kobo.annotation_content_hash(kind, color_internal, text, note, location, chapter)
        client_time = None
        if source is not None and source.source_raw_hash == raw_hash and source.source_updated_at is not None:
            client_time = source.source_updated_at
        else:
            client_time = annotation.user_modified_at or annotation.update_time or kobo.utc_now()
        client_time = client_time.replace(microsecond=0)
        source_id = (
            source.source_annotation_id
            if source is not None and source.source_annotation_id
            else kobo.deterministic_annotation_source_id(annotation.reader_id, annotation.book_id, annotation.id)
        )
        payload = {
            "attachments": {},
            "clientLastModifiedUtc": kobo.kobo_timestamp(client_time),
            "context": None,
            "highlightedText": text,
            "id": source_id,
            "location": location,
            "type": kind,
        }
        if kind != "dogear" or note.strip():
            payload["highlightColor"] = kobo.color_to_kobo(annotation.color)
        if note:
            payload["noteText"] = note
        return payload, source_id, raw_hash, client_time

    def _served_payloads(self, reader, book, persist):
        annotations = (
            self.session.query(Annotation)
            .filter(
                Annotation.reader_id == int(reader.id),
                Annotation.book_id == int(book["id"]),
                Annotation.root_id.is_(None),
                Annotation.is_private.is_(True),
                Annotation.annotation_type.in_(kobo.ANNOTATION_TYPES),
            )
            .order_by(Annotation.id)
            .all()
        )
        sources = self._source_map(reader.id, [annotation.id for annotation in annotations])
        connection_id = self.connection_id(reader.id)
        payloads = []
        now = kobo.utc_now()
        for annotation in annotations:
            source = sources.get(annotation.id)
            location = kobo.location_from_text(source.source_position) if source is not None else None
            if location is None:
                location = self._derive_location(annotation, book)
            if location is None:
                continue
            payload, source_id, raw_hash, client_time = self._annotation_payload(annotation, source, location)
            if persist:
                if source is None:
                    source = AnnotationSource(
                        annotation_id=annotation.id,
                        source_name=kobo.KOBO_SOURCE_NAME,
                        source_connection_id=connection_id,
                        source_annotation_id=source_id,
                        source_position=kobo.location_to_text(location),
                        source_raw_hash=raw_hash,
                        source_updated_at=client_time,
                        source_synced_at=now,
                        source_sync_status="synced",
                    )
                    self.session.add(source)
                    sources[annotation.id] = source
                elif source.source_raw_hash != raw_hash or source.source_position != kobo.location_to_text(location):
                    source.source_position = kobo.location_to_text(location)
                    source.source_raw_hash = raw_hash
                    source.source_updated_at = client_time
                    source.source_synced_at = now
                    source.source_sync_status = "synced"
                    source.source_sync_error = None
                    source.update_time = now
            payloads.append(payload)
        return payloads

    def serve_annotations(self, reader, book, persist=True):
        payloads = self._served_payloads(reader, book, persist=persist)
        if persist:
            self.session.commit()
        return payloads

    def annotations_etag(self, reader, book):
        return kobo.payload_etag(self._served_payloads(reader, book, persist=False))

    def changed_annotation_content_ids(self, reader, body):
        if not isinstance(body, list):
            raise ValueError("expected a JSON array")
        changed = []
        for entry in body:
            if not isinstance(entry, dict):
                continue
            content_id = entry.get("ContentId") or entry.get("contentId")
            etag = entry.get("etag") or entry.get("ETag") or entry.get("Etag") or ""
            if not isinstance(content_id, str) or not content_id.strip():
                continue
            book = self.book_by_uuid(reader, content_id)
            if book is None:
                continue
            current = self.annotations_etag(reader, book)
            if kobo.normalize_etag(etag) != kobo.normalize_etag(current):
                changed.append(kobo.dashed_uuid(book.get("uuid")))
        return changed

    def apply_annotation_patch(self, reader, book, payload):
        if not isinstance(payload, dict):
            raise ValueError("expected a JSON object")
        updated = payload.get("updatedAnnotations")
        if updated is None:
            updated = payload.get("annotations", [])
        deleted = payload.get("deletedAnnotationIds")
        if deleted is None:
            deleted = payload.get("deletedAnnotations", [])
        if not isinstance(updated, list) or not isinstance(deleted, list):
            raise ValueError("invalid annotation patch")
        updated = updated[: kobo.MAX_ANNOTATION_ITEMS]
        deleted = deleted[: kobo.MAX_ANNOTATION_ITEMS]
        connection_id = self.connection_id(reader.id)
        reader_name = _reader_name(reader)
        now = kobo.utc_now()
        changed = 0
        removed = 0

        for item in updated:
            if not isinstance(item, dict):
                continue
            kobo_id = str(item.get("id") or "").strip()
            if not kobo_id or len(kobo_id) > 255:
                continue
            location = kobo.normalize_location(item.get("location"))
            if location is None:
                continue
            text = str(item.get("highlightedText") or "")[: kobo.MAX_ANNOTATION_TEXT]
            note = str(item.get("noteText") or "")[: kobo.MAX_ANNOTATION_TEXT]
            mapped_type = kobo.annotation_type_from_kobo(item)
            color = kobo.normalize_color(kobo.color_from_kobo(item.get("highlightColor")))
            incoming_time = kobo.parse_kobo_timestamp(item.get("clientLastModifiedUtc"))
            if incoming_time is None:
                continue
            chapter = kobo.chapter_from_location(location)
            kind = kobo.kobo_annotation_type(mapped_type, note)
            raw_hash = kobo.annotation_content_hash(kind, color, text, note, location, chapter)
            source = self._source_by_kobo_id(reader.id, kobo_id)
            annotation = source.annotation if source is not None else None
            if source is not None and annotation is None:
                self.session.delete(source)
                self.session.flush()
                source = None
            if annotation is not None and (annotation.reader_id != reader.id or annotation.book_id != int(book["id"])):
                continue
            if annotation is None:
                client_id = kobo.annotation_id_for_source(kobo_id)
                annotation = (
                    self.session.query(Annotation)
                    .filter(
                        Annotation.reader_id == int(reader.id),
                        Annotation.book_id == int(book["id"]),
                        Annotation.client_id == client_id,
                    )
                    .first()
                )
            if annotation is not None:
                if source is None:
                    source = AnnotationSource(
                        annotation_id=annotation.id,
                        source_name=kobo.KOBO_SOURCE_NAME,
                        source_connection_id=connection_id,
                        source_annotation_id=kobo_id,
                    )
                    self.session.add(source)
                    self.session.flush()
                if (
                    source.source_updated_at is not None
                    and incoming_time < source.source_updated_at
                    and raw_hash != source.source_raw_hash
                ):
                    continue
                local_modified = annotation.user_modified_at
                if local_modified is not None and incoming_time < local_modified and raw_hash != source.source_raw_hash:
                    continue
                if raw_hash == source.source_raw_hash:
                    if source.source_updated_at is None:
                        source.source_updated_at = incoming_time
                    source.source_synced_at = now
                    source.source_sync_status = "synced"
                    source.source_sync_error = None
                    continue
                old_quote = annotation.quote_text or ""
                if old_quote != text:
                    annotation.cfi = None
                    annotation.range_cfi = None
                annotation.annotation_type = mapped_type
                annotation.is_private = True
                annotation.quote_text = text
                annotation.content = note
                annotation.color = color
                annotation.chapter = chapter or annotation.chapter or ""
                annotation.user_modified_at = None
                annotation.update_time = now
                source.source_position = kobo.location_to_text(location)
                source.source_raw_hash = raw_hash
                source.source_updated_at = incoming_time
                source.source_synced_at = now
                source.source_sync_status = "synced"
                source.source_sync_error = None
                source.update_time = now
                changed += 1
            else:
                annotation = Annotation(
                    reader_id=int(reader.id),
                    book_id=int(book["id"]),
                    client_id=kobo.annotation_id_for_source(kobo_id),
                    annotation_type=mapped_type,
                    is_private=True,
                    cfi=None,
                    range_cfi=None,
                    chapter=chapter,
                    quote_text=text,
                    content=note,
                    color=color,
                    author_name=reader_name,
                    create_time=now,
                    update_time=now,
                )
                self.session.add(annotation)
                self.session.flush()
                source = AnnotationSource(
                    annotation_id=annotation.id,
                    source_name=kobo.KOBO_SOURCE_NAME,
                    source_connection_id=connection_id,
                    source_annotation_id=kobo_id,
                    source_position=kobo.location_to_text(location),
                    source_raw_hash=raw_hash,
                    source_updated_at=incoming_time,
                    source_synced_at=now,
                    source_sync_status="synced",
                )
                self.session.add(source)
                changed += 1

        ids = [str(value) for value in deleted if isinstance(value, (str, int)) and str(value).strip()][
            : kobo.MAX_ANNOTATION_ITEMS
        ]
        if ids:
            sources = (
                self.session.query(AnnotationSource)
                .filter(
                    AnnotationSource.source_name == kobo.KOBO_SOURCE_NAME,
                    AnnotationSource.source_connection_id == connection_id,
                    AnnotationSource.source_annotation_id.in_(ids),
                )
                .all()
            )
            for source in sources:
                annotation = source.annotation
                if annotation is None or annotation.reader_id != reader.id or annotation.book_id != int(book["id"]):
                    continue
                self.session.delete(annotation)
                removed += 1
            self.session.flush()
        return changed, removed
