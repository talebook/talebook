import json
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from tornado.escape import json_decode

from webserver.handlers.base import CONF, BaseHandler, auth, js
from webserver.i18n import _
from webserver.models import BookVersionMember, Item


VERSION_TYPES = {"original", "translation", "reprint"}
CANDIDATE_LIMIT = 25
MYSQL_DEADLOCK = 1213
MAX_WRITE_ATTEMPTS = 3


def valid_type(value):
    return isinstance(value, str) and value in VERSION_TYPES


class VersionHandler(BaseHandler):
    def prepare(self):
        self.set_header("Cache-Control", "private, no-store")
        super().prepare()

    def book_uuid(self, book_id):
        return self.cache.field_for("uuid", book_id)

    def visible_uuid(self, book_id):
        return self.book_uuid(book_id) if self.can_view_book(book_id) else None

    def can_edit(self, book_id):
        return bool(
            self.current_user
            and self.current_user.can_edit()
            and (self.is_admin() or self.is_book_owner(book_id, self.user_id()))
        )

    def summary(self, book_id):
        return {
            "id": book_id,
            "title": self.cache.field_for("title", book_id),
            "authors": list(self.cache.field_for("authors", book_id) or ()),
            "publisher": self.cache.field_for("publisher", book_id) or "",
        }

    @staticmethod
    def not_found():
        return {"err": "book.not_found", "msg": _("书籍不存在")}

    @staticmethod
    def forbidden():
        return {"err": "permission", "msg": _("没有权限编辑该书籍")}

    @staticmethod
    def invalid():
        return {"err": "params.invalid", "msg": _("请选择书籍与有效的版本类型")}

    def payload(self):
        try:
            data = json_decode(self.request.body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def write_transaction(self, operation, *args):
        mysql = self.session.get_bind().dialect.name in {"mysql", "mariadb"}
        for _attempt in range(MAX_WRITE_ATTEMPTS):
            try:
                return operation(*args)
            except IntegrityError:
                self.session.rollback()
                return {"err": "book.version.conflict", "msg": _("版本关联已变化，请刷新后重试")}
            except OperationalError as error:
                self.session.rollback()
                if not mysql or error.orig.args[:1] != (MYSQL_DEADLOCK,):
                    raise
                # InnoDB rolls back the deadlock victim. Retry permission
                # checks and membership reads along with the write.
        return {"err": "book.version.retry", "msg": _("版本关联暂时无法保存，请重试")}

    def lock_members(self, source_uuid, target_uuid):
        # SQLite ignores FOR UPDATE. Acquire its write lock before reading
        # memberships. On MySQL, lock existing rows in primary-key order.
        if self.session.get_bind().dialect.name == "sqlite":
            self.session.execute(
                update(BookVersionMember)
                .where(BookVersionMember.book_uuid == source_uuid)
                .values(book_id=BookVersionMember.book_id)
                .execution_options(synchronize_session=False)
            )
        rows = self.session.scalars(
            select(BookVersionMember)
            .where(BookVersionMember.book_uuid.in_((source_uuid, target_uuid)))
            .order_by(BookVersionMember.book_uuid)
            .with_for_update()
        )
        return {row.book_uuid: row for row in rows}


class BookVersions(VersionHandler):
    @js
    def get(self, book_id):
        book_id = int(book_id)
        book_uuid = self.visible_uuid(book_id)
        if not book_uuid:
            return self.not_found()
        member = self.session.get(BookVersionMember, book_uuid)
        versions = []
        if member:
            hidden_ids = self._get_private_book_ids()
            rows = self.session.scalars(
                select(BookVersionMember)
                .where(BookVersionMember.work_id == member.work_id, BookVersionMember.book_uuid != book_uuid)
                .order_by(BookVersionMember.book_id)
            )
            for row in rows:
                if row.book_id not in hidden_ids and self.book_uuid(row.book_id) == row.book_uuid:
                    versions.append(
                        {
                            **self.summary(row.book_id),
                            "version_type": row.version_type,
                            "can_edit": self.can_edit(row.book_id),
                        }
                    )
        return {
            "err": "ok",
            "version_type": member.version_type if member else None,
            "can_edit": self.can_edit(book_id),
            "versions": versions,
        }

    @js
    @auth
    def post(self, book_id):
        book_id = int(book_id)
        data = self.payload()
        target_id = data.get("book_id")
        target_type = data.get("version_type")
        if type(target_id) is not int or not 0 < target_id <= 2**31 - 1 or target_id == book_id or not valid_type(target_type):
            return self.invalid()
        return self.write_transaction(self.link, book_id, target_id, data.get("source_type"), target_type)

    def link(self, book_id, target_id, source_type, target_type):
        source_uuid = self.visible_uuid(book_id)
        target_uuid = self.visible_uuid(target_id)
        if not source_uuid or not target_uuid or source_uuid == target_uuid:
            return self.not_found()
        if not self.can_edit(book_id) or not self.can_edit(target_id):
            return self.forbidden()

        members = self.lock_members(source_uuid, target_uuid)
        if target_uuid in members:
            return {"err": "book.version.conflict", "msg": _("所选书籍已有版本关联，请刷新后重试")}
        source = members.get(source_uuid)
        if source is None:
            if not valid_type(source_type):
                return self.invalid()
            source = BookVersionMember(book_uuid=source_uuid, book_id=book_id, work_id=uuid4().hex, version_type=source_type)
            self.session.add(source)
        self.session.add(
            BookVersionMember(book_uuid=target_uuid, book_id=target_id, work_id=source.work_id, version_type=target_type)
        )
        self.session.commit()
        return {"err": "ok"}


class BookVersion(VersionHandler):
    def change(self, book_id, version_id, *, remove):
        version_type = None if remove else self.payload().get("version_type")
        return self.write_transaction(self.update_member, int(book_id), int(version_id), version_type, remove)

    def update_member(self, book_id, version_id, version_type, remove):
        source_uuid = self.visible_uuid(book_id)
        target_uuid = self.visible_uuid(version_id)
        if not source_uuid or not target_uuid:
            return self.not_found()
        if not self.can_edit(book_id) or not self.can_edit(version_id):
            return self.forbidden()
        if not remove and not valid_type(version_type):
            return self.invalid()
        members = self.lock_members(source_uuid, target_uuid)
        source, target = members.get(source_uuid), members.get(target_uuid)
        if not source or not target or source.work_id != target.work_id:
            return {"err": "book.version.not_found", "msg": _("版本关联不存在")}
        if remove:
            self.session.delete(target)
        else:
            target.version_type = version_type
        self.session.commit()
        return {"err": "ok"}

    @js
    @auth
    def put(self, book_id, version_id):
        return self.change(book_id, version_id, remove=False)

    @js
    @auth
    def delete(self, book_id, version_id):
        return self.change(book_id, version_id, remove=True)


class BookVersionCandidates(VersionHandler):
    @js
    @auth
    async def get(self, book_id):
        book_id = int(book_id)
        if not self.visible_uuid(book_id):
            return self.not_found()
        if not self.can_edit(book_id):
            return self.forbidden()
        keyword = self.get_argument("name", "")
        if not keyword:
            return {"err": "ok", "books": []}
        matches = set(await self.search_library(keyword))
        matches.discard(book_id)
        matches.difference_update(self._get_private_book_ids())
        if not self.is_admin() and not int(CONF.get("auto_login", 0)):
            owned = self.session.scalars(select(Item.book_id).where(Item.collector_id == self.user_id()))
            matches.intersection_update(owned)

        books = []
        for candidate_id in sorted(matches, reverse=True):
            candidate_uuid = self.book_uuid(candidate_id)
            if candidate_uuid and not self.session.get(BookVersionMember, candidate_uuid):
                books.append(self.summary(candidate_id))
                if len(books) == CANDIDATE_LIMIT:
                    break
        return {"err": "ok", "books": books}


def routes():
    return [
        (r"/api/book/([1-9][0-9]{0,9})/versions", BookVersions),
        (r"/api/book/([1-9][0-9]{0,9})/versions/candidates", BookVersionCandidates),
        (r"/api/book/([1-9][0-9]{0,9})/versions/([1-9][0-9]{0,9})", BookVersion),
    ]
