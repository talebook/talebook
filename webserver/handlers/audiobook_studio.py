"""Production audiobook studio, scoped to the original book's production permissions."""

import asyncio
import base64
import datetime
import json
import os
import shutil
import sys
import tempfile
import uuid
import zipfile
from pathlib import Path

from book2audio.chapters import clean_draft
from book2audio.script import normalize_prompt
from sqlalchemy.orm import defer
from tornado.iostream import StreamClosedError
from tornado.web import HTTPError

from webserver.base_path import public_url
from webserver.handlers.audiobook import (
    CONF,
    _edition_dict,
    _job_dict,
    _json_body,
    _range,
    can_produce_audiobook,
    owns_studio,
    studio_key,
)
from webserver.handlers.base import BaseHandler, auth, js
from webserver.models import (
    AudiobookChapter,
    AudiobookEdition,
    AudiobookJob,
    AudiobookStudio,
    AudiobookStudioProject,
    studio_project_query,
)
from webserver.services import audiobook_studio as studio
from webserver.services import studio_bge
from webserver.services.audiobook import (
    ACTIVE_JOB_STATUSES,
    CALL_TRACE_FILE,
    AudiobookLeaseLost,
    AudiobookScheduler,
    AudiobookStorage,
    VoicebookProcess,
    _safe_manifest_asset,
    confirm_audiobook_job_plan,
    create_audiobook_job_plan,
    initialize_audiobook_job_plan,
    read_script_workspace,
    stable_json_hash,
    utcnow,
)


def snapshot(edition):
    path = AudiobookStorage().resolve(edition.script_path, must_exist=True)
    return json.loads((path.parent / "studio.json").read_text(encoding="utf-8"))


class StudioList(BaseHandler):
    def legacy_cards(self, versions):
        # Only project identifiers and summary data are needed here. A job's
        # progress, script and logs are loaded when the reader opens its book.
        jobs = self.session.query(AudiobookJob.book_id, AudiobookJob.edition_id, AudiobookJob.config, AudiobookJob.update_time)
        if not self.is_admin():
            jobs = jobs.filter(AudiobookJob.creator_id == self.user_id())
        grouped = {}
        for book_id, edition_id, config, updated in jobs.yield_per(200):
            if (config or {}).get("studio"):
                continue
            group = grouped.setdefault(book_id, {"editions": set(), "saved_at": 0})
            group["editions"].add(edition_id)
            group["saved_at"] = max(group["saved_at"], int(updated.timestamp() * 1000))
        if not grouped:
            return []
        cards = []
        for book in self.get_books(ids=list(grouped)):
            group = grouped[book["id"]]
            available = [versions[ident] for ident in group["editions"] if ident in versions]
            published = next((number for status, number in available if status == "published"), 0)
            cards.append(
                {
                    "legacy": True,
                    "book_id": book["id"],
                    "project_key": None,
                    "title": book["title"],
                    "book_title": book["title"],
                    "author": "、".join(book.get("authors") or []),
                    "cover": public_url(f"/get/cover/{book['id']}.jpg"),
                    "saved_at": group["saved_at"],
                    "versions": len(available),
                    "published": bool(published),
                    "published_version": published,
                }
            )
        return cards

    @js
    @auth
    def get(self):
        if not self.can_use_audio_studio():
            return {"err": "permission", "msg": "没有使用有声书工作室的权限"}
        projects = []
        for model in (AudiobookStudio, AudiobookStudioProject):
            # Check access before reading potentially large scripts and embedded covers.
            columns = [model.book_id, model.title, AudiobookJob.create_time, AudiobookJob.config, AudiobookJob.creator_id]
            if model is AudiobookStudioProject:
                columns.append(model.project_key)
            rows = self.session.query(*columns).outerjoin(AudiobookJob, model.latest_job_id == AudiobookJob.id)
            projects.extend(rows)
        include_legacy = self.get_argument("include_legacy", "") == "1"
        editions = self.session.query(
            AudiobookEdition.id, AudiobookEdition.book_id, AudiobookEdition.status, AudiobookEdition.config
        ).filter(AudiobookEdition.status.in_(["ready", "historical", "partial", "published"]))
        stats = {}
        legacy_versions = {}
        for ident, book_id, status, config in editions.yield_per(200):
            if (config or {}).get("studio"):
                book_stats = stats.setdefault((book_id, config.get("studio_project")), {"versions": 0, "published_version": 0})
                book_stats["versions"] += 1
                if status == "published":
                    book_stats["published_version"] = int(config.get("revision_number", 1))
            elif include_legacy:
                legacy_versions[ident] = (status, (config or {}).get("revision_number", 1))
        cards = []
        for project in projects:
            book_id = project.book_id
            key = getattr(project, "project_key", None)
            if not owns_studio(self, project.config, project.creator_id) or not can_produce_audiobook(self, book_id):
                continue
            book = self.get_book(book_id, raise_exception=False)
            if book:
                current = studio_project_query(self.session, book_id, key).first()
                if not current:
                    continue
                draft = current.draft or {}
                saved_at = (draft.get("editor") or {}).get("savedAt")
                if not saved_at and project.create_time:
                    saved_at = int(project.create_time.timestamp() * 1000)
                query = f"?revision={current.revision}" + (f"&project={key}" if key else "")
                counts = stats.get((book_id, key), {"versions": 0, "published_version": 0})
                cards.append(
                    {
                        "book_id": book_id,
                        "project_key": key,
                        "title": project.title,
                        "book_title": book["title"],
                        "author": draft.get("author") or "、".join(book.get("authors") or []),
                        "saved_at": saved_at or 0,
                        "cover": public_url(f"/media/audio-studio/{book_id}/cover") + query if draft.get("cover") else "",
                        "published": bool(counts["published_version"]),
                        **counts,
                    }
                )
        if include_legacy:
            cards.extend(self.legacy_cards(legacy_versions))
        return {"err": "ok", "projects": cards}


def latest_full_edition(session, book_id, key=None):
    editions = (
        session.query(AudiobookEdition)
        .join(AudiobookJob, AudiobookJob.edition_id == AudiobookEdition.id)
        .filter(
            AudiobookEdition.book_id == int(book_id),
            AudiobookEdition.status.in_(("published", "historical", "ready")),
            AudiobookJob.status == "completed",
            AudiobookJob.chapter_selection == "",
        )
        .order_by(AudiobookEdition.id.desc())
    )
    return next(
        (
            edition
            for edition in editions
            if (edition.config or {}).get("studio") and edition.config.get("studio_project") == key
        ),
        None,
    )


class StudioProjectHandler(BaseHandler):
    def project(self, book_id):
        if not can_produce_audiobook(self, book_id) or not self.get_book(book_id, raise_exception=False):
            return None
        key = studio_key(self, book_id, self.get_argument("project", None))
        model = AudiobookStudioProject if key else AudiobookStudio
        # Authenticate the project before fetching its potentially large draft.
        project = studio_project_query(self.session, book_id, key).options(defer(model.draft)).first()
        if not project:
            return None
        job = self.session.get(AudiobookJob, project.latest_job_id)
        if not job or not owns_studio(self, job.config, job.creator_id):
            return None
        return project

    def asset_dir(self, project):
        job = self.session.get(AudiobookJob, project.latest_job_id)
        return AudiobookStorage().studio_assets(project.book_id, job.config)

    def lock_revision(self, project, revision):
        if type(revision) is not int:
            return False
        return (
            studio_project_query(self.session, project.book_id, getattr(project, "project_key", None))
            .filter_by(revision=revision)
            .update({type(project).revision: type(project).revision + 1}, synchronize_session="fetch")
            == 1
        )


def casting_preview(job, storage):
    if not job or job.cancel_requested or job.mode != "advanced" or job.status not in {"inspecting", "awaiting_review"}:
        return None
    attempt = ((job.data or {}).get("voicebook_invocation") or {}).get("attempt_id")
    if not attempt or not (job.config or {}).get("studio"):
        return None
    try:
        data = json.loads((storage.job_dir(job.id) / "casting.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and data.pop("attempt_id", None) == attempt:
        # Old previews count fragmented headings. Open the reconciled draft instead.
        if data.pop("layout_version", None) != 2 and job.status == "awaiting_review":
            return None
        return data
    return None


class StudioToneReview(StudioProjectHandler):
    @js
    @auth
    def get(self, book_id):
        project = self.project(book_id)
        if not project:
            return {"err": "not_found", "msg": "工作室项目不存在"}
        self.set_header("Cache-Control", "private, no-store")
        try:
            return {"err": "ok", **studio_bge.status(self.asset_dir(project).parent)}
        except (OSError, ValueError):
            return {"err": "ok", "status": "failed"}

    @js
    @auth
    def post(self, book_id):
        project = self.project(book_id)
        if not project or not project.draft:
            return {"err": "not_found", "msg": "剧本尚未就绪"}
        try:
            return {"err": "ok", **studio_bge.start(self.asset_dir(project).parent, studio.current_draft(project.draft))}
        except (OSError, RuntimeError, ValueError):
            return {"err": "ok", "status": "failed"}


class StudioDetail(StudioProjectHandler):
    @js
    @auth
    def get(self, book_id):
        status_only = self.get_argument("status", "") == "1"
        project = self.project(book_id)
        if not project:
            return {"err": "not_found", "msg": "工作室项目不存在"}
        jobs = self.session.query(AudiobookJob).filter_by(book_id=int(book_id)).order_by(AudiobookJob.id.desc())
        versions = self.session.query(AudiobookEdition).filter_by(book_id=int(book_id)).order_by(AudiobookEdition.id.desc())
        scoped_jobs = [
            j
            for j in jobs
            if (j.config or {}).get("studio") and j.config.get("studio_project") == getattr(project, "project_key", None)
        ]
        result = {
            "err": "ok",
            "revision": project.revision,
            "title": project.title,
            "jobs": [_job_dict(j) for j in scoped_jobs],
            "versions": [
                _edition_dict(e)
                for e in versions
                if (e.config or {}).get("studio") and e.config.get("studio_project") == getattr(project, "project_key", None)
            ],
            "can_publish": True,
            "can_regenerate_chapter": latest_full_edition(self.session, book_id, getattr(project, "project_key", None))
            is not None,
        }
        if self.get_argument("casting", "") == "1" and scoped_jobs and project.revision <= 1:
            preview = casting_preview(scoped_jobs[0], AudiobookStorage())
            if preview:
                result["casting"] = preview
        if not status_only:
            waiting = scoped_jobs and scoped_jobs[0].status == "awaiting_review"
            draft = studio.current_draft(project.draft)
            result["draft"] = clean_draft(draft) if waiting else draft
        return result

    @js
    @auth
    def patch(self, book_id):
        project = self.project(book_id)
        if not project or not project.draft:
            return {"err": "not_found", "msg": "剧本尚未就绪"}
        try:
            body = _json_body(self)
            draft = body.get("draft")
            studio.validate(draft, self.asset_dir(project))
            draft = studio.current_draft(draft)
            with tempfile.TemporaryDirectory() as temp:
                studio.write_snapshot(draft, Path(temp))
            if not self.lock_revision(project, body.get("revision")):
                return {"err": "revision.conflict", "msg": "草稿已更新，请先保留本地修改再重新载入"}
            project.draft = draft
            project.title = draft["title"]
            self.session.commit()
            return {"err": "ok", "revision": project.revision}
        except ValueError as exc:
            return {"err": "script.invalid", "msg": str(exc)}


def _read_calls(directory, **filters):
    path = directory / CALL_TRACE_FILE
    if path.is_symlink() or not path.is_file():
        return {"calls": [], "next_before": None}
    from book2audio.call_trace import read_calls

    return read_calls(path, **filters)


class StudioJobCalls(StudioProjectHandler):
    @js
    @auth
    def get(self, book_id, job_id):
        self.set_header("Cache-Control", "private, no-store")
        project = self.project(book_id)
        job = self.session.get(AudiobookJob, int(job_id)) if project and len(job_id) <= 18 else None
        if (
            not job
            or job.book_id != project.book_id
            or not (job.config or {}).get("studio")
            or job.config.get("studio_project") != getattr(project, "project_key", None)
            or not owns_studio(self, job.config, job.creator_id)
        ):
            return {"err": "not_found", "msg": "生成任务不存在"}

        def positive_number(name, default=None, maximum=2**63 - 1):
            value = self.get_argument(name, None)
            if value is None:
                return default
            if not value.isdecimal() or len(value) > 19 or not 1 <= int(value) <= maximum:
                raise ValueError()
            return int(value)

        try:
            chapter = positive_number("chapter")
            before = positive_number("before")
            limit = positive_number("limit", 50, 100)
        except ValueError:
            return {"err": "params.invalid", "msg": "章节或分页参数无效"}
        # A standalone chapter snapshot starts at 1. A revision uses the full book numbering.
        selection = job.chapter_selection or ""
        original = int(selection) if selection.isdecimal() and not (job.data or {}).get("revision") else None
        if original and chapter and chapter != original:
            return {"err": "ok", "calls": [], "next_before": None}
        page = _read_calls(AudiobookStorage().job_dir(job.id), chapter=1 if original else chapter, before=before, limit=limit)
        if original:
            for call in page["calls"]:
                call["chapter"] = original
        return {"err": "ok", **page}


class StudioAssets(StudioProjectHandler):
    @js
    @auth
    def post(self, book_id):
        project = self.project(book_id)
        if not project:
            return {"err": "not_found", "msg": "项目不存在"}
        if shutil.disk_usage(AudiobookStorage().root).free < float(CONF.get("AUDIOBOOK_MIN_FREE_GB", 5)) * 1024**3:
            return {"err": "audiobook.disk_low", "msg": "可用磁盘空间不足"}
        try:
            digest = studio.store_audio(self.asset_dir(project), self.request.body)
        except ValueError as exc:
            return {"err": "audio.invalid", "msg": str(exc)}
        return {"err": "ok", "asset": digest}


def copy_baseline(storage, source, target, draft, number):
    original = snapshot(source)
    if number < 1 or number > len(draft["chapters"]):
        raise ValueError("章节不存在")

    def other_content(doc):
        return (
            doc.get("prompt", ""),
            [{**role, "prompt": role.get("prompt", "")} for role in doc["characters"]],
            doc["opening"] if number != 1 else None,
            doc.get("protagonist_voices"),
            [c["id"] for c in doc["chapters"]],
            [c for i, c in enumerate(doc["chapters"], 1) if i != number],
            [doc["assets"][t["file"]] for i, c in enumerate(doc["chapters"], 1) if i != number for t in c["tracks"]],
        )

    if other_content(original) != other_content(draft):
        raise ValueError("角色、章节顺序或其他章节已改变，请生成整本")
    manifest = json.loads(storage.resolve(source.manifest_path, must_exist=True).read_text(encoding="utf-8"))
    for chapter in manifest["chapters"]:
        for key in ("audio", "timeline"):
            _, asset = _safe_manifest_asset(storage.edition_dir(source.id), chapter[key], key)
            dest = target / "baseline" / f"{chapter['number']:04d}-{key}{asset.suffix}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(asset, dest)
            except OSError:
                shutil.copyfile(asset, dest)
            chapter[key] = dest.relative_to(target).as_posix()
    path = target / "baseline.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return storage.relative(path)


class StudioGenerate(StudioProjectHandler):
    @js
    @auth
    def post(self, book_id):
        project = self.project(book_id)
        if not project or not project.draft:
            return {"err": "not_found", "msg": "剧本尚未就绪"}
        storage = AudiobookStorage()
        if (
            not CONF.get("AUDIOBOOK_ENABLED", True)
            or shutil.disk_usage(storage.root).free < float(CONF.get("AUDIOBOOK_MIN_FREE_GB", 5)) * 1024**3
        ):
            return {"err": "audiobook.unavailable", "msg": "制作功能关闭或磁盘空间不足"}
        cleanup = None
        try:
            body = _json_body(self)
            if not self.lock_revision(project, body.get("revision")):
                return {"err": "revision.conflict", "msg": "草稿已更新，请重新载入"}
            job = self.session.get(AudiobookJob, project.latest_job_id)
            if job.status in ACTIVE_JOB_STATUSES and job.status != "awaiting_review":
                return {"err": "state.conflict", "msg": "请等待当前生成任务完成"}
            engine = body.get("engine", job.config["engine"])
            if engine not in VoicebookProcess(AudiobookStorage()).engines():
                return {"err": "state.invalid", "msg": "语音引擎无效"}
            prior = self.session.get(AudiobookEdition, job.edition_id)
            project.draft = studio.current_draft(project.draft)
            if job.status == "awaiting_review":
                project.draft = clean_draft(project.draft)
            number = body.get("chapter_number")
            baseline = None
            if number is not None:
                if type(number) is not int or not 1 <= number <= len(project.draft["chapters"]):
                    return {"err": "state.invalid", "msg": "所选的章节不存在"}
                baseline = latest_full_edition(self.session, book_id, getattr(project, "project_key", None))
                if baseline is not None:
                    prior = baseline
            if job.status == "awaiting_review":
                edition = prior
                AudiobookScheduler._write_worker_job(
                    self.session, job, AudiobookScheduler._job_write_conditions(job), {AudiobookJob.update_time: utcnow()}
                )
            else:
                versions = self.session.query(AudiobookEdition.config).filter_by(book_id=int(book_id))
                version = (
                    max(
                        int((config or {}).get("revision_number", 1))
                        for (config,) in versions
                        if (config or {}).get("studio")
                        and config.get("studio_project") == getattr(project, "project_key", None)
                    )
                    + 1
                )
                config = {**job.config, "revision_number": version, "revision_of_edition_id": prior.id}
                # Keep the creator of legacy projects even when an administrator generates a revision.
                creator = self.user_id() if config.get("studio_owner") else job.creator_id
                edition = AudiobookEdition(book_id=int(book_id), created_by=creator, engine=prior.engine, config=config)
                self.session.add(edition)
                self.session.flush()
                cleanup = storage.edition_dir(edition.id)
                job = AudiobookJob(
                    book_id=int(book_id),
                    edition_id=edition.id,
                    creator_id=creator,
                    mode="advanced",
                    config=config,
                    config_hash=stable_json_hash([edition.id, project.revision]),
                    data={"plan": create_audiobook_job_plan("advanced")},
                    chapter_selection="",
                )
                self.session.add(job)
                self.session.flush()
            job.config = {**job.config, "engine": engine}
            edition.engine = engine
            edition.config = {**edition.config, "engine": engine}
            directory = storage.edition_dir(edition.id) / f"draft-{project.revision}"
            cleanup = cleanup or directory
            frozen = project.draft
            if number is not None and baseline is None:
                frozen = {**frozen, "include_opening": number == 1, "chapters": [frozen["chapters"][number - 1]]}
                job.chapter_selection = str(number)
            script = studio.write_snapshot(frozen, directory)
            edition.script_path = storage.relative(script)
            if baseline is not None:
                edition.manifest_path = copy_baseline(storage, prior, storage.edition_dir(edition.id), project.draft, number)
                job.data = {
                    **job.data,
                    "revision": {"source_edition_id": prior.id, "scope": "chapter", "chapter_number": number},
                }
            initialize_audiobook_job_plan(job, read_script_workspace(script))
            confirm_audiobook_job_plan(job)
            job.data = {**job.data, "inspected": True, "confirmed": True}
            job.status, job.phase = "queued", "QUEUED"
            project.latest_job_id = job.id
            self.session.commit()
        except Exception as exc:
            if cleanup and cleanup.is_dir():
                shutil.rmtree(cleanup)
            self.session.rollback()
            if isinstance(exc, AudiobookLeaseLost):
                return {"err": "state.conflict", "msg": "任务已改变，请重新载入"}
            if isinstance(exc, ValueError):
                return {"err": "script.invalid", "msg": str(exc)}
            raise
        AudiobookScheduler().wake()
        return {"err": "ok", "job": _job_dict(job), "revision": project.revision}


_auditions = set()


class StudioTakes(StudioProjectHandler):
    def _line(self, book_id, line_id):
        project = self.project(book_id)
        if project and project.draft:
            for i in range(len(project.draft["chapters"])):
                for row in studio.chapter_rows(project.draft, i):
                    if row["id"] == line_id:
                        return project, row if project.draft.get("script_version") == 2 else studio.legacy_line(row)
        return None, None

    @js
    @auth
    def get(self, book_id, line_id):
        project, row = self._line(book_id, line_id)
        if not row:
            return {"err": "not_found", "msg": "段落不存在"}
        history = self.asset_dir(project).parent / "takes" / line_id
        takes = [json.loads(p.read_text(encoding="utf-8")) for p in history.glob("*.json")]
        engine = self.session.get(AudiobookJob, project.latest_job_id).config["engine"]
        takes = [take if take.get("script_version") == 2 else studio.legacy_line(take) for take in takes]
        for take in takes:
            take["applied_voice_key"] = studio.voice_key(project.draft, {**take, "prompt": row.get("prompt", "")}, engine)
        return {"err": "ok", "takes": sorted(takes, key=lambda v: v["created_at"], reverse=True)}

    def on_connection_close(self):
        if getattr(self, "_cancel_preview", None):
            self._cancel_preview.touch()
        super().on_connection_close()

    async def stream_preview(self, runner, directory, text, voice, engine, prompt):
        options = runner.generation_options(engine)
        request = dict(
            text=text,
            voice=voice,
            engine=engine,
            prompt=prompt,
            ffmpeg=studio._ffmpeg_command(),
            options=dict(zip(options[::2], options[1::2], strict=True)),
        )
        self.set_header("Content-Type", "application/x-ndjson")
        self.set_header("X-Accel-Buffering", "no")
        self.set_header("Cache-Control", "private, no-store")
        self._cancel_preview = Path(directory) / "cancel"
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                str(Path(studio.__file__).with_name("audiobook_preview.py")),
                cwd=directory,
                env=runner.environment(engine, trace_directory=Path(directory)),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            proc.stdin.write(json.dumps(request).encode())
            proc.stdin.close()

            async def pump():
                total = 0
                tail = b""
                while data := await proc.stdout.read(12288):
                    data = tail + data
                    size = len(data) & ~1
                    tail = data[size:]
                    if size and not self._cancel_preview.exists():
                        total += size
                        self.write(json.dumps({"pcm": base64.b64encode(data[:size]).decode()}) + "\n")
                        await self.flush()
                if await proc.wait() or not total or tail:
                    raise ValueError("试听失败")

            await asyncio.wait_for(pump(), timeout=180)
            self.finish(
                json.dumps({"err": "ok", "done": True, "calls": _read_calls(Path(directory), limit=100)["calls"]}) + "\n"
            )
        except StreamClosedError:
            pass
        except (ValueError, OSError, TimeoutError):
            self.finish(
                json.dumps(
                    {
                        "err": "voicebook.unavailable",
                        "msg": "试听失败，请重试",
                        "calls": _read_calls(Path(directory), limit=100)["calls"],
                    }
                )
                + "\n"
            )
        finally:
            self._cancel_preview = None
            if proc and proc.returncode is None:
                proc.kill()
                await proc.communicate()

    @js
    @auth
    async def post(self, book_id, line_id):
        self.set_header("Cache-Control", "private, no-store")
        project, row = self._line(book_id, line_id)
        if not row or not CONF.get("AUDIOBOOK_ENABLED", True):
            return {"err": "state.invalid", "msg": "段落不可生成"}
        body = _json_body(self)
        audition = body.get("preview")
        if project.revision != body.get("revision"):
            return {"err": "revision.conflict", "msg": "草稿已更新，请重新载入"}
        if audition is not None:
            if not isinstance(audition, dict):
                return {"err": "params.invalid", "msg": "试听参数无效"}
            try:
                phrase = studio._field(audition["text"], 5000)
                voice = studio._field(audition.get("voice", ""), 128, empty=True)
                prompt = normalize_prompt(audition.get("prompt", audition.get("direction", "")))
                engine = audition["engine"]
                if engine not in VoicebookProcess(AudiobookStorage()).engines() or any(c in voice for c in "|[]"):
                    raise ValueError()
            except (KeyError, ValueError):
                return {"err": "params.invalid", "msg": "试听文本、音色或模型无效"}
            row = {**row, "text": phrase, "tag": "旁白", "prompt": prompt}
        text = body.get("selection") or row["text"]
        if len(row["text"]) > 5000:
            return {"err": "params.invalid", "msg": "单段试听最多支持 5000 字，请先拆分段落"}
        job = self.session.get(AudiobookJob, project.latest_job_id)
        engine = audition["engine"] if audition is not None else job.config["engine"]
        if engine not in VoicebookProcess(AudiobookStorage()).engines():
            return {"err": "voicebook.unavailable", "msg": "语音服务未配置，请联系管理员"}
        if not isinstance(text, str) or not studio.is_speakable(text, engine) or text not in row["text"]:
            return {"err": "params.invalid", "msg": "请选择本段中最多 5000 字的文本"}
        if book_id in _auditions or len(_auditions) >= max(1, int(CONF.get("AUDIOBOOK_WORKERS", 1))):
            return {"err": "state.conflict", "msg": "正在生成试听，请稍后再试"}
        draft = project.draft
        if audition is not None:
            narrator = next(r for r in draft["characters"] if r["name"] == "旁白")
            draft = {
                **draft,
                "prompt": "",
                "characters": [
                    {**narrator, "prompt": "", "voice_description": "", "voice_overrides": {engine: voice} if voice else {}}
                ],
            }
        assets = self.asset_dir(project)
        if shutil.disk_usage(AudiobookStorage().root).free < float(CONF.get("AUDIOBOOK_MIN_FREE_GB", 5)) * 1024**3:
            return {"err": "audiobook.disk_low", "msg": "可用磁盘空间不足"}
        assets.mkdir(parents=True, exist_ok=True)
        self.session.rollback()
        _auditions.add(book_id)
        calls = []
        try:
            with tempfile.TemporaryDirectory(dir=assets.parent) as directory:
                runner = VoicebookProcess(AudiobookStorage())
                if audition and audition.get("stream") is True and voice and runner.command == ["voicebook-tool"]:
                    from book2audio.voice_casting import all_voice_ids

                    if voice not in all_voice_ids(engine):
                        return {"err": "params.invalid", "msg": "试听音色无效"}
                    return await self.stream_preview(runner, directory, text, voice, engine, prompt)
                from book2audio.script import (
                    ScriptChapter,
                    ScriptCharacter,
                    ScriptSegment,
                    VoicebookScript,
                    write_voicebook_script,
                )

                path = Path(directory)

                def sample(phrase):
                    return ScriptSegment(row["tag"], phrase, prompt=row.get("prompt", ""))

                chapters = [ScriptChapter(1, "试听", [sample(row["text"])])]
                if text != row["text"]:
                    chapters.append(ScriptChapter(2, "选区", [sample(text)]))
                script = VoicebookScript(
                    "试听",
                    prompt=draft.get("prompt", ""),
                    characters=[ScriptCharacter(**r) for r in draft["characters"]],
                    chapters=chapters,
                    protagonist_voices=draft.get("protagonist_voices", {}),
                )
                write_voicebook_script(script, path / "take.script")
                proc = await asyncio.create_subprocess_exec(
                    *runner.command,
                    "generate",
                    str(path / "take.script"),
                    "-o",
                    str(path),
                    "--engine",
                    engine,
                    *runner.generation_options(engine),
                    env=runner.environment(engine, trace_directory=path),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    if await asyncio.wait_for(proc.wait(), timeout=180):
                        raise ValueError("语音服务未能生成试听")
                finally:
                    if proc.returncode is None:
                        proc.kill()
                        await proc.wait()
                    calls = _read_calls(path, limit=100)["calls"]
                # A deleted project cannot acquire new audio after a long-running audition.
                if not self.project(book_id):
                    return {"err": "not_found", "msg": "项目不存在"}
                digest = studio.store_audio(assets, studio.extract_take(path))
                preview = studio.store_audio(assets, studio.extract_take(path, 2)) if len(chapters) == 2 else digest
                take = {
                    "script_version": 2,
                    "asset": digest,
                    "voice_key": studio.voice_key(draft, row, engine),
                    "tag": row["tag"],
                    "text": row["text"],
                    "selection": text if len(chapters) == 2 else "",
                    "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "url": public_url(f"/media/audio-studio/{book_id}/asset/{preview}.wav")
                    + (f"?project={project.project_key}" if getattr(project, "project_key", None) else ""),
                }
                if audition is not None:
                    return {"err": "ok", "take": take, "calls": calls}
                history = assets.parent / "takes" / line_id
                history.mkdir(parents=True, exist_ok=True)
                tmp = path / "take.json"
                tmp.write_text(json.dumps(take, ensure_ascii=False), encoding="utf-8")
                tmp.replace(history / (uuid.uuid4().hex + ".json"))
                return {"err": "ok", "take": take, "calls": calls}
        except (ValueError, OSError, TimeoutError) as exc:
            if not self.project(book_id):
                return {"err": "not_found", "msg": "项目不存在"}
            msg = "试听超时" if isinstance(exc, TimeoutError) else "语音服务未能生成试听"
            return {"err": "voicebook.unavailable", "msg": msg, "calls": calls}
        finally:
            _auditions.discard(book_id)


class StudioCover(StudioProjectHandler):
    def get(self, book_id):
        project = self.project(book_id)
        cover = (project.draft or {}).get("cover") if project else None
        if not cover:
            raise HTTPError(404)
        kind, encoded = cover.split(";base64,", 1)
        self.set_header("Content-Type", kind.removeprefix("data:"))
        self.set_header("Cache-Control", "private, no-cache")
        self.finish(base64.b64decode(encoded))


class StudioAssetAudio(StudioProjectHandler):
    def get(self, book_id, digest):
        project = self.project(book_id)
        if not project:
            raise HTTPError(404)
        path = studio.asset_path(self.asset_dir(project), digest)
        if not path.is_file():
            raise HTTPError(404)
        _range(self, path, "audio/wav", cache_control="private, no-store")

    head = get


def previewable(handler, edition_id):
    edition = handler.session.get(AudiobookEdition, int(edition_id))
    if (
        edition
        and can_produce_audiobook(handler, edition.book_id)
        and owns_studio(handler, edition.config, edition.created_by)
        and handler.get_book(edition.book_id, raise_exception=False)
        and (edition.config or {}).get("studio")
        and edition.status in {"ready", "published", "historical", "partial"}
    ):
        return edition
    return None


def write_archive(target, chapters):
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_STORED) as archive:
        for number, path in chapters:
            archive.write(path, arcname=f"{number:04d}.mp3")


class StudioExport(BaseHandler):
    async def get(self, edition_id):
        edition = previewable(self, edition_id)
        if not edition:
            raise HTTPError(404)
        storage = AudiobookStorage()
        chapters = [
            (c.number, storage.resolve(c.audio_path, must_exist=True))
            for c in self.session.query(AudiobookChapter).filter_by(edition_id=edition.id).order_by(AudiobookChapter.number)
        ]
        with tempfile.TemporaryFile() as output:
            await asyncio.to_thread(write_archive, output, chapters)
            self.set_header("Content-Length", output.tell())
            self.set_header("Content-Type", "application/zip")
            self.set_header("Content-Disposition", f'attachment; filename="audiobook-{edition_id}.zip"')
            self.set_header("Cache-Control", "private, no-store")
            output.seek(0)
            while block := output.read(256 * 1024):
                self.write(block)
                await self.flush()


class StudioVersion(BaseHandler):
    @js
    @auth
    def get(self, edition_id):
        edition = previewable(self, edition_id)
        if not edition:
            return {"err": "not_found", "msg": "制作版本不存在"}
        chapters = self.session.query(AudiobookChapter).filter_by(edition_id=edition.id).order_by(AudiobookChapter.number)
        return {
            "err": "ok",
            "snapshot": snapshot(edition),
            "download_url": public_url(f"/media/audio-studio/{edition.id}/book.zip"),
            "chapters": [
                {
                    "number": c.number,
                    "title": c.title,
                    "url": public_url(f"/media/audio-studio/{edition.id}/chapter/{c.number}.mp3"),
                    "duration_ms": c.duration_ms,
                }
                for c in chapters
            ],
        }


class StudioPreview(BaseHandler):
    def get(self, edition_id, number):
        edition = previewable(self, edition_id)
        if not edition:
            raise HTTPError(404)
        chapter = self.session.query(AudiobookChapter).filter_by(edition_id=edition.id, number=int(number)).first()
        if not chapter:
            raise HTTPError(404)
        _range(self, AudiobookStorage().resolve(chapter.audio_path, must_exist=True), cache_control="private, no-store")

    head = get


def routes():
    return [
        (r"/api/book/([0-9]+)/audio-studio/line/([a-f0-9]{32})/takes", StudioTakes),
        (r"/api/book/([0-9]+)/audio-studio/job/([0-9]+)/calls", StudioJobCalls),
        (r"/media/audio-studio/([0-9]+)/asset/([a-f0-9]{64})\.wav", StudioAssetAudio),
        (r"/media/audio-studio/([0-9]+)/book\.zip", StudioExport),
        (r"/api/audio-studios", StudioList),
        (r"/media/audio-studio/([0-9]+)/cover", StudioCover),
        (r"/api/book/([0-9]+)/audio-studio", StudioDetail),
        (r"/api/book/([0-9]+)/audio-studio/tone-review", StudioToneReview),
        (r"/api/book/([0-9]+)/audio-studio/assets", StudioAssets),
        (r"/api/book/([0-9]+)/audio-studio/versions", StudioGenerate),
        (r"/api/audio/([0-9]+)/studio-version", StudioVersion),
        (r"/media/audio-studio/([0-9]+)/chapter/([0-9]+)\.mp3", StudioPreview),
    ]
