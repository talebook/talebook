#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Regression tests for shared prepare() gates on OPDS handlers."""

import json
from unittest import mock

from tornado import web

from tests.test_main import TestApp
from tests.test_main import setUpModule as init


def setUpModule():
    init()


class TestOpdsPrepareGates(TestApp):
    def setUp(self):
        super().setUp()
        conf = mock.patch.dict("webserver.handlers.opds.CONF", {"OPDS_ENABLED": True})
        conf.start()
        self.addCleanup(conf.stop)

    def test_maintenance_mode_rejects_opds_requests(self):
        from webserver.handlers.opds import OpdsHandler

        with (
            mock.patch("webserver.services.application_upgrade.MAINTENANCE") as maintenance,
            mock.patch.object(OpdsHandler, "render_navigation", side_effect=AssertionError("must not render")),
        ):
            maintenance.exists.return_value = True
            for path in ("/opds/", "/opds/v2/"):
                with self.subTest(path=path):
                    rsp = self.fetch(path)
                    self.assertEqual(rsp.code, 503)
                    self.assertEqual(json.loads(rsp.body)["err"], "maintenance")

    def test_opds_requests_are_counted_for_upgrade_probe(self):
        from webserver.handlers.base import BaseHandler
        from webserver.handlers.opds import OpdsHandler

        baseline = BaseHandler.upgrade_requests
        observed = []
        original_render = OpdsHandler.render_navigation

        def spy(handler, feed, updated):
            observed.append(BaseHandler.upgrade_requests)
            return original_render(handler, feed, updated)

        with mock.patch.object(OpdsHandler, "render_navigation", spy):
            rsp = self.fetch("/opds/")
        self.assertEqual(rsp.code, 200)
        self.assertEqual(observed, [baseline + 1])
        self.assertEqual(BaseHandler.upgrade_requests, baseline)

    def test_opds_releases_upgrade_count_on_error(self):
        from webserver.handlers.base import BaseHandler
        from webserver.handlers.opds import OpdsHandler

        baseline = BaseHandler.upgrade_requests
        with mock.patch.object(OpdsHandler, "render_navigation", side_effect=web.HTTPError(500)):
            rsp = self.fetch("/opds/")
        self.assertEqual(rsp.code, 500)
        self.assertEqual(BaseHandler.upgrade_requests, baseline)

    def test_health_probe_reports_busy_for_inflight_requests(self):
        from webserver.handlers.base import BaseHandler

        BaseHandler.upgrade_requests += 1
        try:
            busy = self.json("/api/upgrade/health")
            self.assertTrue(busy["busy"])
        finally:
            BaseHandler.upgrade_requests -= 1
