# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Daryl Dimalanta
"""Process-level schedule serialization and supported-library boundaries."""

import json
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from budget_tools import scheduled_workflow as workflow
from budget_tools.api import ApiError
from tests.test_scheduled_contract import ScheduleFixture


class ScheduledProcessTests(ScheduleFixture, unittest.TestCase):
    def test_two_processes_serialize_distinct_drafts_for_one_template(self):
        a = self.draft("draft-update", "schedule-a", "--memo", "Fictional process A")
        b = self.draft("draft-update", "schedule-a", "--memo", "Fictional process B")
        shared = Path(self.temp.name) / "server.json"
        shared.write_text(json.dumps(self.server.records))
        script = r"""
import json, sys
from pathlib import Path
from datetime import date
from unittest.mock import patch
from budget_tools.api import YnabClient
from budget_tools.state import StateStore
from budget_tools import scheduled_workflow
from tests.test_scheduled_contract import ScheduleServer
state,shared,draft,ready=map(Path,sys.argv[1:])
with patch('budget_tools.state.assert_local_storage'), patch('budget_tools.scheduled.utc_today',return_value=date(2001,1,1)):
    store=StateStore(state);server=ScheduleServer()
    def transport(method,*args):
        server.records=json.loads(shared.read_text())
        result=server.transport(method,*args)
        if method!='GET':shared.write_text(json.dumps(server.records))
        return result
    client=YnabClient('synthetic-token',transport=transport)
    ready.write_text('ready')
    try:scheduled_workflow.execute(store,str(draft),client_factory=lambda:client,confirm=str(draft))
    except ValueError:sys.exit(1)
"""
        children = []
        try:
            with self.store.exclusive_lock("scheduled-plan:plan-a"):
                for i, draft in enumerate((a, b)):
                    ready = Path(self.temp.name) / f"ready-{i}"
                    children.append(
                        subprocess.Popen(
                            [
                                sys.executable,
                                "-c",
                                script,
                                str(self.store.root),
                                str(shared),
                                draft,
                                str(ready),
                            ],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            text=True,
                        )
                    )
                end = time.monotonic() + 10
                while not all((Path(self.temp.name) / f"ready-{i}").exists() for i in (0, 1)):
                    self.assertLess(time.monotonic(), end, "children did not reach workflow")
                    time.sleep(0.01)
                self.assertEqual(
                    json.loads(shared.read_text())["schedule-a"]["memo"], "Fictional service"
                )
                self.assertTrue(all(child.poll() is None for child in children))
            output = [child.communicate(timeout=10) for child in children]
            self.assertEqual(sorted(child.returncode for child in children), [0, 1], output)
            self.assertEqual(
                sorted(self.store.load_draft(d)["status"] for d in (a, b)), ["applied", "pending"]
            )
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.communicate(timeout=5)

    def test_direct_library_cancellation_cannot_cancel_attempted_write(self):
        draft = self.draft()
        self.server.error = 503
        with self.assertRaises(ApiError) as caught:
            workflow.execute(self.store, draft, client_factory=lambda: self.client, confirm=draft)
        self.assertEqual(caught.exception.status, 503)
        with self.assertRaises(ValueError):
            workflow.execute(
                self.store, draft, client_factory=lambda: self.client, command="cancel"
            )
        self.assertEqual(len(self.server.writes), 1)
