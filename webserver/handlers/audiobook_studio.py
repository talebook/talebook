"""Production audiobook studio, scoped to the original book's production permissions."""

import asyncio
import base64
import datetime
import json
import os
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path

from tornado.web import HTTPError

from webserver.base_path import public_url
from webserver.handlers.audiobook import (
    CONF,
    _edition_dict,
    _job_dict,
    _json_body,
    _range,
    can_produce_audiobook,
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
from webserver.services.audiobook import (
    ACTIVE_JOB_STATUSES,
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


def asset_dir(book_id):
    return AudiobookStorage().resolve(f"studios/{int(book_id)}/assets")


def snapshot(edition):
    path = AudiobookStorage().resolve(edition.script_path, must_exist=True)
    return json.loads((path.parent / "studio.json").read_text(encoding="utf-8"))


class StudioList(BaseHandler):
    @js
    @auth
    def get(self):
        projects = [(book, title, None) for book, title in self.session.query(AudiobookStudio.book_id, AudiobookStudio.title)]
        projects.extend(
            self.session.query(
                AudiobookStudioProject.book_id, AudiobookStudioProject.title, AudiobookStudioProject.project_key
            )
        )
        editions = self.session.query(AudiobookEdition.book_id, AudiobookEdition.status, AudiobookEdition.config)
        stats = {}
        for book_id, status, config in editions:
            if (config or {}).get("studio") and status in {"ready", "historical", "partial", "published"}:
                book_stats = stats.setdefault((book_id, config.get("studio_project")), {"versions": 0, "published_version": 0})
                book_stats["versions"] += 1
                if status == "published":
                    book_stats["published_version"] = int(config.get("revision_number", 1))
        cards = []
        for book_id, title, key in projects:
            if not can_produce_audiobook(self, book_id):
                continue
            book = self.get_book(book_id, raise_exception=False)
            if book:
                project = studio_project_query(self.session, book_id, key).first()
                draft = project.draft or {}
                query = f"?revision={project.revision}" + (f"&project={key}" if key else "")
                counts = stats.get((book_id, key), {"versions": 0, "published_version": 0})
                cards.append(
                    {
                        "book_id": book_id,
                        "project_key": key,
                        "title": title,
                        "book_title": book["title"],
                        "author": draft.get("author") or "、".join(book.get("authors") or []),
                        "saved_at": (draft.get("editor") or {}).get("savedAt") or 0,
                        "cover": public_url(f"/media/audio-studio/{book_id}/cover") + query if draft.get("cover") else "",
                        "published": bool(counts["published_version"]),
                        **counts,
                    }
                )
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
        if can_produce_audiobook(self, book_id) and self.get_book(book_id, raise_exception=False):
            return studio_project_query(self.session, book_id, self.get_argument("project", None)).first()
        return None

    def lock_revision(self, project, revision):
        if type(revision) is not int:
            return False
        return (
            studio_project_query(self.session, project.book_id, getattr(project, "project_key", None))
            .filter_by(revision=revision)
            .update({type(project).revision: type(project).revision + 1}, synchronize_session="fetch")
            == 1
        )


class StudioDetail(StudioProjectHandler):
    @js
    @auth
    def get(self, book_id):
        project = self.project(book_id)
        if not project:
            return {"err": "not_found", "msg": "工作室项目不存在"}
        jobs = self.session.query(AudiobookJob).filter_by(book_id=int(book_id)).order_by(AudiobookJob.id.desc())
        versions = self.session.query(AudiobookEdition).filter_by(book_id=int(book_id)).order_by(AudiobookEdition.id.desc())
        result = {
            "err": "ok",
            "revision": project.revision,
            "title": project.title,
            "jobs": [
                _job_dict(j)
                for j in jobs
                if (j.config or {}).get("studio") and j.config.get("studio_project") == getattr(project, "project_key", None)
            ],
            "versions": [
                _edition_dict(e)
                for e in versions
                if (e.config or {}).get("studio") and e.config.get("studio_project") == getattr(project, "project_key", None)
            ],
            "can_publish": self.is_admin(),
            "can_regenerate_chapter": latest_full_edition(self.session, book_id, getattr(project, "project_key", None))
            is not None,
        }
        if self.get_argument("status", "") != "1":
            result["draft"] = project.draft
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
            studio.validate(draft, asset_dir(book_id))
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


class StudioAssets(StudioProjectHandler):
    @js
    @auth
    def post(self, book_id):
        if not self.project(book_id):
            return {"err": "not_found", "msg": "项目不存在"}
        if shutil.disk_usage(AudiobookStorage().root).free < float(CONF.get("AUDIOBOOK_MIN_FREE_GB", 5)) * 1024**3:
            return {"err": "audiobook.disk_low", "msg": "可用磁盘空间不足"}
        try:
            digest = studio.store_audio(asset_dir(book_id), self.request.body)
        except ValueError as exc:
            return {"err": "audio.invalid", "msg": str(exc)}
        return {"err": "ok", "asset": digest}


def copy_baseline(storage, source, target, draft, number):
    original = snapshot(source)
    if number < 1 or number > len(draft["chapters"]):
        raise ValueError("章节不存在")

    def other_content(doc):
        return (
            doc["characters"],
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
            if engine not in ("edgetts", "qwen3tts"):
                return {"err": "state.invalid", "msg": "语音引擎无效"}
            prior = self.session.get(AudiobookEdition, job.edition_id)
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
                edition = AudiobookEdition(book_id=int(book_id), created_by=self.user_id(), engine=prior.engine, config=config)
                self.session.add(edition)
                self.session.flush()
                cleanup = storage.edition_dir(edition.id)
                job = AudiobookJob(
                    book_id=int(book_id),
                    edition_id=edition.id,
                    creator_id=self.user_id(),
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
                        return project, row
        return None, None

    @js
    @auth
    def get(self, book_id, line_id):
        project, row = self._line(book_id, line_id)
        if not row:
            return {"err": "not_found", "msg": "段落不存在"}
        history = asset_dir(book_id).parent / "takes" / line_id
        takes = [json.loads(p.read_text(encoding="utf-8")) for p in history.glob("*.json")]
        engine = self.session.get(AudiobookJob, project.latest_job_id).config["engine"]
        for take in takes:
            take["applied_voice_key"] = studio.voice_key(project.draft, take, engine)
        return {"err": "ok", "takes": sorted(takes, key=lambda v: v["created_at"], reverse=True)}

    @js
    @auth
    async def post(self, book_id, line_id):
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
                engine = audition["engine"]
                if (
                    engine not in ("edgetts", "qwen3tts")
                    or not studio.SPEAKABLE_RE.search(phrase)
                    or any(c in voice for c in "|[]")
                ):
                    raise ValueError()
            except (KeyError, ValueError):
                return {"err": "params.invalid", "msg": "试听文本、音色或模型无效"}
            row = {**row, "text": phrase, "tag": "旁白"}
        text = body.get("selection") or row["text"]
        if len(row["text"]) > 5000:
            return {"err": "params.invalid", "msg": "单段试听最多支持 5000 字，请先拆分段落"}
        if not isinstance(text, str) or not studio.SPEAKABLE_RE.search(text) or text not in row["text"]:
            return {"err": "params.invalid", "msg": "请选择本段中最多 5000 字的文本"}
        if book_id in _auditions or len(_auditions) >= max(1, int(CONF.get("AUDIOBOOK_WORKERS", 1))):
            return {"err": "state.conflict", "msg": "正在生成试听，请稍后再试"}
        job = self.session.get(AudiobookJob, project.latest_job_id)
        engine = audition["engine"] if audition is not None else job.config["engine"]
        draft = project.draft
        if audition is not None:
            narrator = next(r for r in draft["characters"] if r["name"] == "旁白")
            draft = {**draft, "characters": [{**narrator, "voice_overrides": {engine: voice} if voice else {}}]}
        assets = asset_dir(book_id)
        if shutil.disk_usage(AudiobookStorage().root).free < float(CONF.get("AUDIOBOOK_MIN_FREE_GB", 5)) * 1024**3:
            return {"err": "audiobook.disk_low", "msg": "可用磁盘空间不足"}
        assets.mkdir(parents=True, exist_ok=True)
        self.session.rollback()
        _auditions.add(book_id)
        try:
            with tempfile.TemporaryDirectory(dir=assets.parent) as directory:
                from book2audio.script import (
                    ScriptChapter,
                    ScriptCharacter,
                    ScriptSegment,
                    VoicebookScript,
                    write_voicebook_script,
                )

                path = Path(directory)
                chapters = [ScriptChapter(1, "试听", [ScriptSegment(row["tag"], row["text"])])]
                if text != row["text"]:
                    chapters.append(ScriptChapter(2, "选区", [ScriptSegment(row["tag"], text)]))
                script = VoicebookScript(
                    "试听",
                    characters=[ScriptCharacter(**r) for r in draft["characters"]],
                    chapters=chapters,
                    protagonist_voices=draft.get("protagonist_voices", {}),
                )
                write_voicebook_script(script, path / "take.script")
                runner = VoicebookProcess(AudiobookStorage())
                proc = await asyncio.create_subprocess_exec(
                    *runner.command,
                    "generate",
                    str(path / "take.script"),
                    "-o",
                    str(path),
                    "--engine",
                    engine,
                    *runner.generation_options(engine),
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
                # A deleted project cannot acquire new audio after a long-running audition.
                if not self.project(book_id):
                    return {"err": "not_found", "msg": "项目不存在"}
                digest = studio.store_audio(assets, studio.extract_take(path))
                preview = studio.store_audio(assets, studio.extract_take(path, 2)) if len(chapters) == 2 else digest
                take = {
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
                    return {"err": "ok", "take": take}
                history = assets.parent / "takes" / line_id
                history.mkdir(parents=True, exist_ok=True)
                tmp = path / "take.json"
                tmp.write_text(json.dumps(take, ensure_ascii=False), encoding="utf-8")
                tmp.replace(history / (uuid.uuid4().hex + ".json"))
                return {"err": "ok", "take": take}
        except (ValueError, OSError, TimeoutError) as exc:
            return {"err": "voicebook.unavailable", "msg": str(exc) or "试听超时"}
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
        if not self.project(book_id):
            raise HTTPError(404)
        path = studio.asset_path(asset_dir(book_id), digest)
        if not path.is_file():
            raise HTTPError(404)
        _range(self, path, "audio/wav", cache_control="private, no-store")

    head = get


def previewable(handler, edition_id):
    edition = handler.session.get(AudiobookEdition, int(edition_id))
    if (
        edition
        and can_produce_audiobook(handler, edition.book_id)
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
        (r"/media/audio-studio/([0-9]+)/asset/([a-f0-9]{64})\.wav", StudioAssetAudio),
        (r"/media/audio-studio/([0-9]+)/book\.zip", StudioExport),
        (r"/api/audio-studios", StudioList),
        (r"/media/audio-studio/([0-9]+)/cover", StudioCover),
        (r"/api/book/([0-9]+)/audio-studio", StudioDetail),
        (r"/api/book/([0-9]+)/audio-studio/assets", StudioAssets),
        (r"/api/book/([0-9]+)/audio-studio/versions", StudioGenerate),
        (r"/api/audio/([0-9]+)/studio-version", StudioVersion),
        (r"/media/audio-studio/([0-9]+)/chapter/([0-9]+)\.mp3", StudioPreview),
    ]
