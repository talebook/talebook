import datetime
import json
import os
import subprocess
import sys
import time
import wave
from types import SimpleNamespace
from unittest import mock

import pytest

from tests import PYTHON_CLI
from tests.test_audiobook_reliability import (
    _revision_fixture,
    _scheduler,
    _session_maker,
    _write_chapter_files,
    _write_manifest,
)
from webserver import models
from webserver.handlers.audiobook import _job_dict
from webserver.services.audiobook import (
    CALL_TRACE_FILE,
    PROGRESS_SCHEMA,
    AudiobookStorage,
    VoicebookProcess,
    audiobook_job_generation,
    audiobook_job_plan,
    reset_for_retry,
)


@pytest.fixture
def running_job(tmp_path):
    maker = _session_maker()
    storage = AudiobookStorage(tmp_path)
    storage.ensure()
    fixture = _revision_fixture(maker, storage)
    scheduler = _scheduler(maker, storage)
    scheduler._begin_invocation(fixture.job_id, 2, "GENERATING")
    session = maker()
    job = session.get(models.AudiobookJob, fixture.job_id)
    yield SimpleNamespace(scheduler=scheduler, session=session, job=job, storage=storage)
    session.close()


def event(job, seq, *, completed=1, total=4, status="running", stage="synthesizing", **extra):
    invocation = job.data["voicebook_invocation"]
    timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
    snapshot = {
        "schema": PROGRESS_SCHEMA,
        "status": status,
        "stage": stage,
        "unit": "speech_segment",
        "total": total,
        "completed": completed,
        "active": 0,
        "retrying": 0,
        "failed": 0,
        "cancelled": 0,
        "pending": total - completed,
        "queued": 0,
        "active_requests": 0,
        "concurrency": 3,
        "retries": 0,
        "cache_hits": 0,
        "chapters_total": 1,
        "chapters_completed": 0,
        "updated_at": timestamp,
        "waiting": None,
    }
    return {
        "schema": PROGRESS_SCHEMA,
        "task_id": invocation["task_id"],
        "attempt_id": invocation["attempt_id"],
        "seq": seq,
        "event": "heartbeat",
        "at": timestamp,
        "snapshot": snapshot,
        **extra,
    }


def refresh(fixture):
    fixture.session.expire_all()
    return fixture.session.get(models.AudiobookJob, fixture.job.id)


def test_absolute_counts_survive_duplicate_out_of_order_and_refresh(running_job):
    f = running_job
    f.scheduler._consume_event(f.job.id, event(f.job, 5, completed=2))
    f.scheduler._consume_event(f.job.id, event(f.job, 5, completed=3))
    f.scheduler._consume_event(f.job.id, event(f.job, 2, completed=1))
    f.scheduler._consume_event(f.job.id, event(f.job, 6, completed=2))
    job = refresh(f)
    public = _job_dict(job)
    assert public["generation"]["snapshot"]["completed"] == 2
    assert public["generation"]["seq"] == 6
    assert public["generation"]["connection"] == "live"
    assert public["plan"]["overall_percent"] is None
    assert job.progress == 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("task_id", "other-book"),
        ("attempt_id", "old-attempt"),
        ("schema", "voicebook-progress.v9"),
        ("seq", True),
        ("seq", "1"),
        ("seq", 0),
    ],
)
def test_wrong_identity_version_and_sequence_cannot_overwrite(running_job, field, value):
    f = running_job
    f.scheduler._consume_event(f.job.id, {**event(f.job, 1), field: value})
    job = refresh(f)
    assert job.last_event_seq == -1
    assert not audiobook_job_generation(job)["available"]


def test_invalid_snapshot_does_not_replace_confirmed_state(running_job):
    f = running_job
    f.scheduler._consume_event(f.job.id, event(f.job, 1))
    bad = event(f.job, 2)
    bad["snapshot"]["completed"] = 100
    f.scheduler._consume_event(f.job.id, bad)
    assert refresh(f).data["generation"]["completed"] == 1
    assert f.job.last_event_seq == 1


def test_lost_lease_rejects_previous_workers_events(running_job):
    f = running_job
    f.job.lease_owner = "new-worker"
    f.session.commit()
    f.scheduler._consume_event(f.job.id, event(f.job, 1))
    assert not audiobook_job_generation(refresh(f))["available"]


def test_retry_clears_old_percentage_errors_counts_and_attempt(running_job):
    f = running_job
    old = event(f.job, 100, completed=3)
    f.scheduler._consume_event(f.job.id, old)
    job = refresh(f)
    job.status = "failed"
    job.progress = 0.95
    job.error_message = "old failure"
    f.session.commit()
    reset_for_retry(f.storage, job)
    f.session.commit()
    assert not audiobook_job_generation(job)["available"]
    assert job.progress == 0
    assert not job.error_message
    job.status = "generating"
    job.lease_owner = "test-worker"
    job.lease_until = datetime.datetime.now() + datetime.timedelta(minutes=1)
    job.attempts += 1
    f.session.commit()
    f.scheduler._begin_invocation(job.id, 2, "GENERATING")
    job = refresh(f)
    assert job.data["voicebook_invocation"]["attempt_id"] != old["attempt_id"]
    f.scheduler._consume_event(job.id, old)
    f.scheduler._consume_event(job.id, event(job, 1, completed=0))
    assert refresh(f).data["generation"]["completed"] == 0
    assert f.job.last_event_seq == 1


@pytest.mark.parametrize(
    "status,reason",
    [
        ("rate_queued", "request_interval"),
        ("rate_limit_retry", "rate_limited"),
        ("retrying", "network_error"),
        ("cooling_down", "shared_cooldown"),
    ],
)
def test_waiting_keeps_real_counts_and_next_request_plan(running_job, status, reason):
    f = running_job
    waiting = event(f.job, 1, completed=2, status=status)
    waiting["snapshot"]["waiting"] = {
        "reason": reason,
        "retry_count": 2,
        "next_request_at": "2030-01-01T00:00:00Z",
        "unit_id": "must-not-retain-extra-data",
        "text": "must-not-retain-text",
    }
    f.scheduler._consume_event(f.job.id, waiting)
    snapshot = _job_dict(refresh(f))["generation"]["snapshot"]
    assert snapshot["completed"] == 2
    assert snapshot["status"] == status
    assert snapshot["waiting"] == {
        "reason": reason,
        "retry_count": 2,
        "next_request_at": "2030-01-01T00:00:00Z",
    }


def test_scheduler_heartbeat_does_not_hide_stalled_progress(running_job):
    f = running_job
    f.scheduler._consume_event(f.job.id, event(f.job, 1))
    job = refresh(f)
    invocation = {**job.data["voicebook_invocation"], "last_received_at": "2020-01-01T00:00:00+00:00"}
    job.data = {**job.data, "voicebook_invocation": invocation}
    f.session.commit()
    assert f.scheduler._control(job.id)["lease_owned"]
    assert audiobook_job_generation(refresh(f))["connection"] == "stale"
    assert job.data["generation"]["completed"] == 1


def test_inspection_stays_live_without_events_while_worker_renews_lease(running_job):
    f = running_job
    job = f.job
    job.status = "inspecting"
    job.phase = "INSPECTING"
    job.update_time = datetime.datetime.now() - datetime.timedelta(minutes=1)
    invocation = {**job.data["voicebook_invocation"], "last_received_at": "2020-01-01T00:00:00+00:00"}
    job.data = {**job.data, "voicebook_invocation": invocation}
    f.session.commit()
    assert audiobook_job_generation(job)["connection"] == "stale"

    assert f.scheduler._control(job.id)["lease_owned"]
    job = refresh(f)
    generation = _job_dict(job)["generation"]
    assert generation["connection"] == "live"
    assert generation["attempt_id"] == invocation["attempt_id"]
    assert generation["snapshot"] is None

    job.lease_until = datetime.datetime.now() - datetime.timedelta(seconds=1)
    f.session.commit()
    assert audiobook_job_generation(job)["connection"] == "interrupted"


def test_generator_completed_does_not_complete_host_and_failed_event_keeps_reason(running_job):
    f = running_job
    f.scheduler._consume_event(
        f.job.id, event(f.job, 1, completed=4, status="completed", stage="completed", event="completed")
    )
    job = refresh(f)
    assert job.status == "generating"
    assert audiobook_job_plan(job)["overall_percent"] is None
    f.scheduler._consume_event(
        job.id,
        event(job, 2, event="failed", status="failed", code="WaitBudgetExceeded", message="累计等待已耗尽", retryable=True),
    )
    assert refresh(f).error_code == "WaitBudgetExceeded"
    assert f.job.error_message == "累计等待已耗尽"


def test_provider_network_error_gives_actionable_message(running_job):
    f = running_job
    f.scheduler._consume_event(
        f.job.id,
        event(
            f.job,
            1,
            event="failed",
            status="failed",
            code="QwenTTSAPIError",
            message="HTTPS connection failed",
            reason="network_error",
            retryable=True,
        ),
    )
    job = refresh(f)
    assert job.error_code == "QwenTTSAPIError"
    assert job.error_message == "无法连接所选在线语音服务。请检查服务器网络，或切换语音引擎后重试。"
    assert job.data["generation_retryable"] is True


@pytest.mark.parametrize("problem", ["incomplete", "empty_audio", "invalid_timeline"])
def test_unusable_output_never_completes_host(running_job, problem):
    f = running_job
    job = f.job
    job.data = {**job.data, "revision": {}}
    job.status = "finalizing"
    f.session.commit()
    directory = f.storage.edition_dir(job.edition_id)
    chapter = _write_chapter_files(directory, 1, "new")
    _write_manifest(directory, [chapter], status="running" if problem == "incomplete" else "completed")
    if problem == "empty_audio":
        (directory / chapter["audio"]).write_bytes(b"")
    elif problem == "invalid_timeline":
        (directory / chapter["timeline"]).write_text("invalid", encoding="utf-8")
    with pytest.raises(ValueError):
        f.scheduler._finalize(job.id)
    assert refresh(f).status != "completed"
    assert f.job.progress == 0


def test_valid_output_finishes_host_only_after_database_commit(running_job):
    f = running_job
    f.job.data = {**f.job.data, "revision": {}}
    f.job.chapter_selection = ""
    f.job.status = "finalizing"
    f.session.commit()
    directory = f.storage.edition_dir(f.job.edition_id)
    _write_manifest(directory, [_write_chapter_files(directory, 1, "new")])
    f.scheduler._finalize(f.job.id)
    assert refresh(f).status == "completed"
    assert f.job.progress == 1
    assert audiobook_job_plan(f.job)["overall_percent"] == 100


def test_cancel_at_publication_boundary_does_not_complete(running_job):
    f = running_job
    f.job.cancel_requested = True
    f.session.commit()
    f.scheduler._finalize(f.job.id)
    assert refresh(f).status == "cancelled"
    assert f.job.progress == 0


def test_extended_edge_catalog_is_manual_only(tmp_path):
    from book2audio.edge_voices import edge_voices
    from book2audio.script import ScriptCharacter
    from book2audio.tool_pipeline import speakable_pattern
    from book2audio.voice_casting import EDGE_VOICES, assign_cast

    role = ScriptCharacter(name="旁白")
    assert assign_cast([role], [], "edgetts")["旁白"].voice in {v.voice_id for v in EDGE_VOICES}
    pattern = speakable_pattern("edgetts")
    assert pattern.search("Добрый день") and pattern.search("مرحبًا")
    assert not pattern.search("……？！ — _")
    for item in edge_voices():
        role.voice_overrides = {"edgetts": item["voice_id"]}
        assert assign_cast([role], [], "edgetts")["旁白"].voice == item["voice_id"]
    role.voice_overrides = {"edgetts": "unknown"}
    with pytest.raises(ValueError):
        assign_cast([role], [], "edgetts")
    process = VoicebookProcess(AudiobookStorage(tmp_path))
    with mock.patch.dict("webserver.services.audiobook.CONF", {"VOICEBOOK_COMMAND": "voicebook-tool"}):
        assert process.builtin
    with mock.patch.dict("webserver.services.audiobook.CONF", {"VOICEBOOK_COMMAND": ["external", "tool"]}):
        assert not process.builtin


def test_edge_default_admits_ten_simultaneous_segments_and_preserves_budget(tmp_path):
    from book2audio.edge_budget import EdgeBudget

    worker = VoicebookProcess(AudiobookStorage(tmp_path))
    args = worker.generation_options("edgetts")
    assert args[args.index("--concurrency") + 1] == args[args.index("--edge-max-concurrency") + 1] == "10"
    assert args[args.index("--edge-interval") + 1] == "0"
    path = args[args.index("--edge-budget-path") + 1]
    old = EdgeBudget(path)
    assert old.poll("legacy").admitted
    old.start("legacy")
    assert not old.poll("waiting").admitted
    worker.generation_options("edgetts")
    EdgeBudget(path)
    old.finish("legacy")
    worker.generation_options("edgetts")
    EdgeBudget(path)
    old.abandon("waiting")
    with old.connect() as db:
        db.execute("UPDATE state SET cooldown_until=123, rate_limits=2")
        before = db.execute("SELECT next_start FROM state").fetchone()[0]
    worker.generation_options("edgetts")
    budget = EdgeBudget(path, interval=0, concurrency=10)
    with budget.connect() as db:
        row = db.execute("SELECT next_start,requests,window_requests,cooldown_until,rate_limits FROM state").fetchone()
        assert tuple(row) == (before, 1, 1, 123, 2)
        db.execute("UPDATE state SET next_start=0")
    for index in range(10):
        assert budget.poll(str(index)).admitted
        budget.start(str(index))
    assert budget.poll("extra").reason == "global_concurrency"


def test_does_not_modify_other_edge_budgets(tmp_path):
    from book2audio.edge_budget import EdgeBudget

    worker = VoicebookProcess(AudiobookStorage(tmp_path))
    path = tmp_path / "rate-limits/edge-budget.sqlite3"
    EdgeBudget(path)
    worker.generation_options("qwen3tts")
    for config in ({"VOICEBOOK_EDGE_BUDGET_PATH": str(path)}, {"VOICEBOOK_EDGE_REQUEST_LIMIT": 100}):
        with mock.patch.dict("webserver.services.audiobook.CONF", config):
            worker.generation_options("edgetts")
        EdgeBudget(path)


def test_invalid_edge_budget_reports_an_actionable_error(tmp_path):
    worker = VoicebookProcess(AudiobookStorage(tmp_path))
    path = tmp_path / "rate-limits/edge-budget.sqlite3"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"invalid database" * 64)
    with pytest.raises(ValueError, match="Edge 共享预算"):
        worker.generation_options("edgetts")


def test_all_workers_books_engines_use_same_budget_and_configuration(tmp_path):
    config = {"VOICEBOOK_EDGE_BUDGET_PATH": "", "VOICEBOOK_EDGE_INTERVAL": 7, "VOICEBOOK_EDGE_MAX_CONCURRENCY": 2,
              "VOICEBOOK_EDGE_CONCURRENCY": 1}
    with mock.patch.dict("webserver.services.audiobook.CONF", config):
        options = [
            VoicebookProcess(AudiobookStorage(tmp_path)).generation_options(engine)
            for engine in ("edgetts", "edgetts", "qwen3tts")
        ]
    for args in options:
        assert args[args.index("--edge-budget-path") + 1] == str(tmp_path / "rate-limits/edge-budget.sqlite3")
        assert args[args.index("--edge-interval") + 1] == "7"
        assert args[args.index("--edge-max-concurrency") + 1] == "2"
    assert options[0][options[0].index("--concurrency") + 1] == "1"
    assert options[2][options[2].index("--concurrency") + 1] == "2"


def test_relative_custom_budget_is_rejected(tmp_path):
    with mock.patch.dict("webserver.services.audiobook.CONF", {"VOICEBOOK_EDGE_BUDGET_PATH": "job/budget.sqlite3"}):
        with pytest.raises(ValueError, match="绝对路径"):
            VoicebookProcess(AudiobookStorage(tmp_path)).generation_options("edgetts")


@pytest.mark.parametrize("version,expected", [("voicebook-tool 0.7.1", 1), ("voicebook-tool 0.8.0", 2), ("unknown", 1)])
def test_legacy_cli_detection(version, expected, tmp_path):
    with mock.patch.object(VoicebookProcess, "health", return_value={"ok": True, "version": version}):
        assert VoicebookProcess(AudiobookStorage(tmp_path)).progress_version() == expected


def test_subprocess_receives_registered_identity_and_shared_options(running_job):
    f = running_job
    command = [PYTHON_CLI, "-u", "-c", "import json,sys; print(json.dumps({'args':sys.argv[1:]}))"]
    records = []
    with mock.patch.object(VoicebookProcess, "command", new_callable=mock.PropertyMock, return_value=command):
        assert VoicebookProcess(f.storage).run(f.job, ["generate", "book.script", "--engine", "edgetts"], records.append) == 0
    args = records[0]["args"]
    assert args[args.index("--progress-version") + 1] == "2"
    assert args[args.index("--attempt-id") + 1] == f.job.data["voicebook_invocation"]["attempt_id"]
    assert args[args.index("--task-id") + 1] == f"talebook-job-{f.job.id}"
    assert args[args.index("--edge-budget-path") + 1] == str(f.storage.root / "rate-limits/edge-budget.sqlite3")
    assert not json.loads((f.storage.job_dir(f.job.id) / "events.jsonl").read_text()).get("snapshot")


def test_trace_path_is_private_to_studio_generation_and_survives_temporary_cleanup(running_job):
    f = running_job
    process = VoicebookProcess(f.storage)
    job_dir = f.storage.job_dir(f.job.id)
    with (
        mock.patch.dict(os.environ, {"VOICEBOOK_TRACE_PATH": "shared.sqlite3"}),
        mock.patch.dict("webserver.services.audiobook.CONF", {"VOICEBOOK_COMMAND": "voicebook-tool"}),
        mock.patch("webserver.services.audiobook.subprocess.Popen") as popen,
    ):
        popen.return_value.poll.return_value = popen.return_value.wait.return_value = 0
        for studio, action in [(False, "generate"), (True, "inspect"), (True, "generate")]:
            f.job.config = {"studio": studio}
            process.run(f.job, [action, "book.script"], lambda _event: None)
            path = popen.call_args.kwargs["env"].get("VOICEBOOK_TRACE_PATH")
            expected = str(job_dir / CALL_TRACE_FILE) if studio and action == "generate" else None
            assert path == expected

    f.job.status = "failed"
    f.job.update_time = datetime.datetime.now() - datetime.timedelta(days=30)
    f.session.commit()
    (job_dir / CALL_TRACE_FILE).touch()
    (job_dir / "temporary").touch()
    # A fresh runner's monotonic clock may still be inside the maintenance interval.
    with (
        mock.patch.dict("webserver.services.audiobook.CONF", {"AUDIOBOOK_MAINTENANCE_SECONDS": 3600}),
        mock.patch("webserver.services.audiobook.time", wraps=time) as clock,
    ):
        f.scheduler._last_maintenance = 5
        clock.monotonic.return_value = 10
        f.scheduler._run_maintenance()
        assert (job_dir / "temporary").is_file()
        clock.monotonic.return_value = 3605
        f.scheduler._run_maintenance()
    assert (job_dir / CALL_TRACE_FILE).is_file()
    assert not (job_dir / "temporary").exists()


def test_pinned_voicebook_generates_real_audio_and_host_publishes(running_job):
    """Exercise the pinned producer, real JSONL snapshots, persistence and publication offline."""
    from book2audio.machine import ProgressEmitter
    from book2audio.tool_pipeline import generate_audio

    f = running_job
    directory = f.storage.edition_dir(f.job.edition_id)
    script = directory / "book.script"
    script.write_text(
        script.read_text(encoding="utf-8").replace("[旁白] 第一章。", "\n".join(f"[旁白] 测试片段{i}。" for i in range(4))),
        encoding="utf-8",
    )
    records = []

    class Stream:
        def write(self, text):
            row = json.loads(text)
            records.append(row)
            f.scheduler._consume_event(f.job.id, row)

        def flush(self):
            pass

    class Synthesizer:
        def synthesize(self, text, voice, engine, output):
            time.sleep(0.025 if "片段0" in text else 0.01)
            with wave.open(str(output), "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(24000)
                audio.writeframes(b"\x10\x00" * 1200)

    invocation = f.job.data["voicebook_invocation"]
    generate_audio(
        script,
        directory,
        engine="qwen3tts",
        synthesizer=Synthesizer(),
        concurrency=3,
        progress=ProgressEmitter(Stream(), version=2, task_id=invocation["task_id"], attempt_id=invocation["attempt_id"]),
    )
    job = refresh(f)
    assert job.data["generation"]["completed"] == job.data["generation"]["total"] == 7
    assert job.data["generation"]["status"] == "completed"
    assert max(row.get("snapshot", {}).get("active_requests", 0) for row in records) in {2, 3}
    assert job.status == "generating" and job.progress == 0
    assert json.loads((directory / ".voicebook/progress.v2.json").read_text())["attempt_id"] == invocation["attempt_id"]
    job.data = {**job.data, "revision": {}}
    job.status = "finalizing"
    f.session.commit()
    f.scheduler._finalize(job.id)
    assert refresh(f).status == "completed"
    assert f.session.query(models.AudiobookChapter).filter_by(edition_id=job.edition_id).count() == 2


def test_two_processes_share_the_host_budget_and_reject_conflicting_config(tmp_path):
    from book2audio.edge_budget import EdgeBudget

    process = VoicebookProcess(AudiobookStorage(tmp_path))
    options = process.generation_options("edgetts")
    path = options[options.index("--edge-budget-path") + 1]
    first = EdgeBudget(path)
    assert first.poll("first-worker").admitted
    first.start("first-worker")
    code = """import json,sys
from book2audio.edge_budget import EdgeBudget
budget=EdgeBudget(sys.argv[1])
admission=budget.poll('second-worker')
print(json.dumps({'admitted':admission.admitted,'reason':admission.reason}))
try:
    EdgeBudget(sys.argv[1], concurrency=2)
except ValueError:
    print('configuration-rejected')
else:
    raise AssertionError('worker config must not silently diverge')
"""
    if os.name == "nt" and hasattr(sys, "executables_location"):
        script = tmp_path / "budget_probe.py"
        script.write_text("import sys\nsys.path.append('C:/talebook/dependencies')\n" + code, encoding="utf-8")
        command = [sys.executable, "-e", str(script), "--", path]
    else:
        command = [PYTHON_CLI, "-c", code, path]
    result = subprocess.run(command, capture_output=True, text=True, timeout=10, check=True)
    admission = json.loads(result.stdout.splitlines()[0])
    assert not admission["admitted"]
    assert admission["reason"] in {"request_interval", "global_concurrency"}
    assert "configuration-rejected" in result.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="Windows packages the Calibre wrapper instead of the console script")
def test_studio_inspect_uses_same_script_and_cast_as_cli(tmp_path):
    book = tmp_path / "dialogue.txt"
    book.write_text("第一章 来客\n杨间说道：“屋里有人吗？”\n老妇人回答：“在这里。”\n杨间道：“谢谢。”", encoding="utf-8")
    storage = AudiobookStorage(tmp_path)
    job = SimpleNamespace(
        id=74,
        config={"studio": True},
        data={"voicebook_invocation": {"version": 2, "task_id": "review", "attempt_id": "test-74"}},
    )
    events = []
    cli, studio = tmp_path / "cli/book.script", tmp_path / "studio/book.script"
    subprocess.run(["voicebook-tool", "inspect", str(book), "-o", str(cli)], check=True)
    with mock.patch.dict("webserver.services.audiobook.CONF", {"VOICEBOOK_COMMAND": "voicebook-tool"}):
        VoicebookProcess(storage).run(job, ["inspect", str(book), "-o", str(studio)], events.append)
    assert cli.read_bytes() == studio.read_bytes()
    preview = json.loads((storage.job_dir(74) / "casting.json").read_bytes())
    assert preview["attempt_id"] == "test-74"
    assert {row["name"] for row in preview["characters"]} >= {"杨间", "旁白", "老妇人"}
    assert events[-1]["event"] == "completed"


def test_only_selected_builtin_provider_receives_credential(tmp_path):
    process = VoicebookProcess(AudiobookStorage(tmp_path))
    openai, doubao = "VOICEBOOK_OPENAI_API_KEY", "VOICEBOOK_DOUBAO_API_KEY"
    with mock.patch.dict("webserver.services.audiobook.CONF", {
        "VOICEBOOK_COMMAND": "voicebook-tool", openai: "openai-secret", doubao: "doubao-secret",
    }), mock.patch.dict(os.environ, {openai: "env-secret", doubao: "env-secret"}):
        assert set(process.engines()) == {"edgetts", "qwen3tts", "openai", "doubao", "doubao3"}
        for engine, sent, omitted in [("openai", openai, doubao), ("doubao", doubao, openai), ("doubao3", doubao, openai)]:
            env = process.environment(engine)
            assert env[sent] == ("openai-secret" if sent == openai else "doubao-secret") and omitted not in env
            assert env[sent] not in str(process.generation_options(engine))
        assert not {openai, doubao}.intersection(process.environment("edgetts"))
        with mock.patch.dict("webserver.services.audiobook.CONF", {"VOICEBOOK_COMMAND": "custom"}):
            assert "openai" not in process.engines()
            with pytest.raises(ValueError):
                process.environment("openai")
