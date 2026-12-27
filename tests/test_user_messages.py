#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import json

from tests.test_main import TestWithUserLogin, get_db
from tests.test_main import setUpModule as init


def setUpModule():
    init()


class TestUserMessagesIdor(TestWithUserLogin):
    def _create_message(self, reader_id, text="notice"):
        from webserver.models import Message

        session = get_db()
        msg = Message(reader_id, "success", text)
        session.add(msg)
        session.commit()
        return msg.id

    def _get_unread(self, msg_id):
        from webserver.models import Message

        session = get_db()
        msg = session.query(Message).filter(Message.id == msg_id).first()
        self.assertIsNotNone(msg)
        return msg.unread

    def _delete_message(self, msg_id):
        from webserver.models import Message

        session = get_db()
        msg = session.query(Message).filter(Message.id == msg_id).first()
        if msg:
            session.delete(msg)
            session.commit()

    def test_cannot_mark_other_users_message_as_read(self):
        other_msg_id = self._create_message(2, "other user message")
        try:
            body = json.dumps({"id": other_msg_id})
            d = self.json("/api/user/messages", method="POST", body=body)
            self.assertEqual(d["err"], "params.not_found")
            self.assertTrue(self._get_unread(other_msg_id))
        finally:
            self._delete_message(other_msg_id)

    def test_can_mark_own_message_as_read(self):
        own_msg_id = self._create_message(1, "own message")
        try:
            body = json.dumps({"id": own_msg_id})
            d = self.json("/api/user/messages", method="POST", body=body)
            self.assertEqual(d["err"], "ok")
            self.assertFalse(self._get_unread(own_msg_id))
        finally:
            self._delete_message(own_msg_id)

    def test_mark_unknown_message_returns_not_found(self):
        from webserver.models import Message

        session = get_db()
        max_id = session.query(Message.id).order_by(Message.id.desc()).limit(1).scalar() or 0
        body = json.dumps({"id": max_id + 1000})
        d = self.json("/api/user/messages", method="POST", body=body)
        self.assertEqual(d["err"], "params.not_found")
