import secrets

from sqlalchemy import insert, literal, select
from sqlalchemy.exc import IntegrityError
from tornado.escape import json_decode

from webserver.handlers.base import BaseHandler, auth, js
from webserver.i18n import _
from webserver.models import (
    BOOK_LIST_NAME_MAX_LENGTH,
    PersonalBookList,
    PersonalBookListEntry,
    is_duplicate_key_error,
)
from webserver.utils import SimpleBookFormatter


def unavailable():
    return {"err": "book_list.not_found", "msg": _("书单或分享链接不可用")}


def serialize_list(book_list):
    return {"id": book_list.id, "name": book_list.name, "share_token": book_list.share_token}


class BookListHandler(BaseHandler):
    def prepare(self):
        self.set_header("Cache-Control", "private, no-store")
        return super().prepare()

    def owned_lists(self):
        return self.session.query(PersonalBookList).filter_by(reader_id=self.user_id())

    def owned_list(self, list_id):
        return self.owned_lists().filter_by(id=int(list_id))

    def list_name(self):
        try:
            data = json_decode(self.request.body)
        except ValueError:
            return None
        name = data.get("name") if isinstance(data, dict) else None
        if isinstance(name, str):
            name = name.strip()
            if 0 < len(name) <= BOOK_LIST_NAME_MAX_LENGTH:
                return name
        return None

    def visible_books(self, list_id):
        rows = self.session.query(PersonalBookListEntry.book_id).filter_by(list_id=list_id).all()
        if not rows:
            return []
        books = self.get_books(ids=[row.book_id for row in rows])
        books.sort(key=lambda book: (book["title"].casefold(), book["id"]))
        return [SimpleBookFormatter(book, self.cdn_url, self.api_url).format() for book in books]


class PersonalBookLists(BookListHandler):
    @js
    @auth
    def get(self):
        lists = self.owned_lists().order_by(PersonalBookList.id.desc()).all()
        return {"err": "ok", "lists": [serialize_list(book_list) for book_list in lists]}

    @js
    @auth
    def post(self):
        name = self.list_name()
        if name is None:
            return {"err": "params.name.invalid", "msg": _("请输入 1 到 100 个字符的书单名称")}
        book_list = PersonalBookList(reader_id=self.user_id(), name=name)
        self.session.add(book_list)
        self.session.commit()
        return {"err": "ok", "list": serialize_list(book_list)}


class PersonalBookListDetail(BookListHandler):
    @js
    @auth
    def get(self, list_id):
        book_list = self.owned_list(list_id).one_or_none()
        if book_list is None:
            return unavailable()
        return {"err": "ok", "list": serialize_list(book_list), "books": self.visible_books(book_list.id)}

    @js
    @auth
    def patch(self, list_id):
        name = self.list_name()
        if name is None:
            return {"err": "params.name.invalid", "msg": _("请输入 1 到 100 个字符的书单名称")}
        book_list = self.owned_list(list_id).one_or_none()
        if book_list is None:
            return unavailable()
        book_list.name = name
        self.session.commit()
        return {"err": "ok"}

    @js
    @auth
    def delete(self, list_id):
        if not self.owned_list(list_id).delete():
            return unavailable()
        # SQLite installations can run without foreign key enforcement.
        self.session.query(PersonalBookListEntry).filter_by(list_id=int(list_id)).delete()
        self.session.commit()
        return {"err": "ok"}


class PersonalBookListMembership(BookListHandler):
    @js
    @auth
    def put(self, list_id, book_id):
        book_id = int(book_id)
        if not self.owned_list(list_id).first():
            return unavailable()
        if not self.get_book(book_id, raise_exception=False):
            return {"err": "params.book.invalid", "msg": _("书籍不存在或不可查看")}

        # Recheck ownership in the insert in case the list was deleted after the lookup.
        target = select(PersonalBookList.id, literal(book_id)).filter_by(id=int(list_id), reader_id=self.user_id())
        try:
            result = self.session.execute(insert(PersonalBookListEntry).from_select(["list_id", "book_id"], target))
            if result.rowcount == 0:
                return unavailable()
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            if not is_duplicate_key_error(error):
                raise
        return {"err": "ok"}

    @js
    @auth
    def delete(self, list_id, book_id):
        if not self.owned_list(list_id).first():
            return unavailable()
        book_id = int(book_id)
        if not self.can_view_book(book_id):
            return {"err": "params.book.invalid", "msg": _("书籍不存在或不可查看")}
        self.session.query(PersonalBookListEntry).filter_by(list_id=int(list_id), book_id=book_id).delete()
        self.session.commit()
        return {"err": "ok"}


class PersonalBookListShare(BookListHandler):
    @js
    @auth
    def put(self, list_id):
        query = self.owned_list(list_id)
        query.filter(PersonalBookList.share_token.is_(None)).update({"share_token": secrets.token_hex(32)})
        book_list = query.one_or_none()
        if book_list is None:
            return unavailable()
        result = serialize_list(book_list)
        self.session.commit()
        return {"err": "ok", "list": result}

    @js
    @auth
    def delete(self, list_id):
        if not self.owned_list(list_id).update({"share_token": None}):
            return unavailable()
        self.session.commit()
        return {"err": "ok"}


class SharedBookList(BookListHandler):
    @js
    @auth
    def get(self, token):
        book_list = self.session.query(PersonalBookList).filter_by(share_token=token).one_or_none()
        if book_list is None:
            return unavailable()
        return {"err": "ok", "name": book_list.name, "books": self.visible_books(book_list.id)}


def routes():
    return [
        (r"/api/book-list", PersonalBookLists),
        (r"/api/book-list/([0-9]+)", PersonalBookListDetail),
        (r"/api/book-list/([0-9]+)/book/([0-9]+)", PersonalBookListMembership),
        (r"/api/book-list/([0-9]+)/share", PersonalBookListShare),
        (r"/api/shared-book-list/([0-9a-f]{64})", SharedBookList),
    ]
