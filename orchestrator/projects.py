"""Projects: a customer's files, and the jobs made from them.

A file is uploaded once and can be rendered many times, so a one-frame test and
the full animation use the same bytes. main.py starts the jobs; this module owns
the files and their deletion.

What could go wrong without anything raising, and what stops it:

- Deletion fails halfway and looks done. `deleted_at` is written only after
  storage confirmed each object is gone. Until then the project says "deleting"
  and the same request can be repeated.
- A file disappears under a running job. Deletion is refused while any machine
  could still work on it. Everything that starts or stops work for a customer
  takes the same lock (lock_customer), so the two cannot cross.
- A late upload lands after deletion. A machine's upload link ends with its
  lease, so a leased frame counts as work in progress, and for UPLOAD_GRACE
  longer because an upload that started in time may finish after it.
- A deleted file's own upload link still works, which would be free storage.
  The space stays taken until the link has ended and the object has been
  deleted a second time (_clear_late_uploads).
- A rejected frame is left behind in storage. Every frame's key is deleted, not
  only the ones recorded as finished.
- Stored files grow without limit. Each customer has a quota, counted from the
  declared size the moment an upload link exists.

Not prevented: until its first link ends, the owner can upload other bytes of
the same size over their own finished file. Only their own renders would change.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import uuid4

import psycopg
from fastapi import APIRouter, HTTPException, Path
from pydantic import AfterValidator, BaseModel, Field

from orchestrator import db, deps, limits, sessions, storage
from orchestrator.models import MAX_SOURCE_BYTES, Strict
from orchestrator.render_state import FRAME_STATUS_SQL

router = APIRouter()
create_limit = limits.RateLimiter(60, 60)

MAX_PROJECTS = 100
MAX_FILES = 100
UPLOAD_LINK_S = 3600
# One request deletes this many objects at most, so it cannot time out on a long
# animation. The caller repeats it until nothing is left.
DELETE_BATCH = 200
DELETE_THREADS = 8
UPLOAD_GRACE = timedelta(minutes=10)

ProjectId = Annotated[str, Path(pattern=r"^prj_[0-9a-f]{32}$")]
FileId = Annotated[str, Path(pattern=r"^fil_[0-9a-f]{32}$")]

# Plain, gzip (before Blender 3.0) and zstd (since) project files.
BLEND_MAGIC = (b"BLENDER", b"\x1f\x8b", b"\x28\xb5\x2f\xfd")


def storage_quota_bytes() -> int:
    """How much one customer may keep. PROJECT_STORAGE_GB, 10 unless set."""
    try:
        return max(0, int(os.getenv("PROJECT_STORAGE_GB", "10"))) * 1024**3
    except ValueError:
        return 10 * 1024**3


def _clean(name: str) -> str:
    name = " ".join(name.split())
    if not name or not name.isprintable():
        raise ValueError("use a name with ordinary, visible characters")
    return name


Name = Annotated[str, Field(max_length=200), AfterValidator(_clean)]


class ProjectRequest(Strict):
    name: Name


class FileRequest(Strict):
    name: Name
    kind: Literal["blend", "video"]
    size_bytes: int = Field(ge=1, le=MAX_SOURCE_BYTES)


class ProjectView(BaseModel):
    project_id: str
    name: str
    # "active", or "deleting" when storage has not confirmed every deletion.
    status: str
    files: int
    stored_bytes: int
    jobs: int
    spent_micros: int
    created_at: datetime
    last_job_at: datetime | None


class ProjectList(BaseModel):
    projects: list[ProjectView]
    stored_bytes: int
    quota_bytes: int


class FileView(BaseModel):
    file_id: str
    project_id: str
    project_name: str
    name: str
    kind: str
    # "uploading", "ready" or "deleting".
    status: str
    bytes: int
    created_at: datetime


class ProjectDetail(ProjectView):
    file_list: list[FileView]


class FileUpload(BaseModel):
    file: FileView
    upload_url: str
    upload_expires_at: datetime


class Deletion(BaseModel):
    status: Literal["deleting", "deleted"]
    objects_left: int


# ------------------------------------------------------------------ shared


def lock_customer(cur: psycopg.Cursor, user_id: str) -> None:
    """Make this customer's changes happen one after another until commit."""
    cur.execute("SELECT 1 FROM users WHERE user_id = %s FOR UPDATE", (user_id,))


# Every number is its own subquery. Joining files, jobs and charges in one query
# would multiply them by each other and still look plausible.
_PROJECTS = """
    SELECT p.*,
        (SELECT COUNT(*) FROM project_files x WHERE x.project_id = p.project_id AND x.deleted_at IS NULL) AS files,
        (SELECT COALESCE(SUM(COALESCE(x.bytes, x.declared_bytes)), 0)::bigint FROM project_files x
          WHERE x.project_id = p.project_id AND x.deleted_at IS NULL) AS stored_bytes,
        (SELECT COUNT(*) FROM render_jobs j WHERE j.project_id = p.project_id) AS jobs,
        (SELECT MAX(j.created_at) FROM render_jobs j WHERE j.project_id = p.project_id) AS last_job_at,
        (SELECT COALESCE(SUM(CASE l.entry_type WHEN 'customer_charge' THEN l.amount_micros
                WHEN 'customer_refund' THEN -l.amount_micros ELSE 0 END), 0)::bigint
           FROM render_jobs j JOIN render_frames f ON f.job_id = j.job_id
           JOIN ledger_entries l ON l.work_kind = 'render' AND l.work_id = f.frame_id
          WHERE j.project_id = p.project_id) AS spent_micros
    FROM projects p WHERE p.user_id = %(user)s AND p.deleted_at IS NULL
"""


def _project(row: dict) -> dict:
    return {**row, "status": "deleting" if row["delete_requested_at"] else "active"}


def _file(row: dict) -> FileView:
    status = "deleting" if row["delete_requested_at"] else "ready" if row["uploaded_at"] else "uploading"
    return FileView(**{**row, "status": status, "bytes": row["bytes"] or row["declared_bytes"]})


def load_project(cur: psycopg.Cursor, project_id: str, user_id: str) -> dict:
    """One project of this customer that is not being deleted, or 404."""
    cur.execute(
        """
        SELECT * FROM projects
        WHERE project_id = %s AND user_id = %s AND delete_requested_at IS NULL
        """,
        (project_id, user_id),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="no such project")
    return row


def load_file(cur: psycopg.Cursor, file_id: str, user_id: str, *, deleting: bool = False) -> dict:
    """One file of this customer, or 404. `deleting` also finds a half-deleted one."""
    cur.execute(
        """
        SELECT x.*, p.name AS project_name FROM project_files x JOIN projects p ON p.project_id = x.project_id
        WHERE x.file_id = %s AND p.user_id = %s AND p.delete_requested_at IS NULL AND x.deleted_at IS NULL
          AND (x.delete_requested_at IS NULL OR %s)
        """,
        (file_id, user_id, deleting),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="no such file")
    return row


def usable_file(cur: psycopg.Cursor, file_id: str, user_id: str, kind: str) -> dict:
    """A finished upload of the right kind, for a job about to be made from it."""
    row = load_file(cur, file_id, user_id)
    if not row["uploaded_at"]:
        raise HTTPException(status_code=409, detail="that file has not finished uploading")
    if row["kind"] != kind:
        wanted = "Blender project" if kind == "blend" else "video"
        raise HTTPException(status_code=409, detail=f"that file is not a {wanted}")
    return row


def check_stored(bucket: storage.Bucket, row: dict) -> None:
    """Measure the object again before machines are sent to fetch it.

    It may have been stored for weeks. If it is gone, every machine would fail
    on it in turn, and each failure would look like that machine's fault.
    """
    try:
        size = bucket.head(row["object_key"])
    except storage.StorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if size != row["bytes"]:
        raise HTTPException(status_code=409, detail="that file is no longer in storage as it was uploaded; add it again")


def _refuse_if_in_use(cur: psycopg.Cursor, column: Literal["project_id", "source_file_id"], value: str) -> None:
    """409 while a machine is working on, or could still be given, one of these jobs."""
    in_use = "still using this. Wait, or cancel first; a frame already being rendered can need ten minutes to finish."
    # A frame that is locked is being taken or reported by a machine right now.
    # Waiting for it could deadlock: that machine's charge needs the customer's
    # row, which this transaction holds.
    try:
        cur.execute(
            f"""
            SELECT 1 FROM render_frames f JOIN render_jobs j ON j.job_id = f.job_id
            WHERE j.{column} = %s AND f.status IN ('queued', 'claimed') ORDER BY f.frame_id FOR UPDATE OF f NOWAIT
            """,  # noqa: S608
            (value,),
        )
    except psycopg.errors.LockNotAvailable as exc:
        raise HTTPException(status_code=409, detail=f"a machine is {in_use}") from exc
    now = deps.utcnow()
    cur.execute(
        f"""
        SELECT COUNT(DISTINCT j.job_id) AS n FROM render_jobs j JOIN render_frames f ON f.job_id = j.job_id
        WHERE j.{column} = %(value)s AND (
            (j.status = 'queued' AND {FRAME_STATUS_SQL} IN ('queued', 'running'))
            OR (f.status = 'claimed' AND f.lease_expires_at > %(late)s))
        """,  # noqa: S608
        {"value": value, "now": now, "late": now - UPLOAD_GRACE, "max_attempts": deps.max_frame_attempts()},
    )
    busy = cur.fetchone()["n"]
    if busy:
        raise HTTPException(
            status_code=409,
            detail=f"{busy} job{'s are' if busy > 1 else ' is'} {in_use}",
        )


# ------------------------------------------------------------------ projects


@router.post("/v1/projects", response_model=ProjectView, status_code=201)
def create_project(req: ProjectRequest, authorization: sessions.Auth = None):
    user = deps.authenticate_session(authorization)
    deps.require_render_enabled(user)
    deps.rate_limit(create_limit, user["user_id"])
    project_id = f"prj_{uuid4().hex}"
    try:
        with db.connect() as conn, conn.cursor() as cur:
            lock_customer(cur, user["user_id"])
            cur.execute("SELECT COUNT(*) AS n FROM projects WHERE user_id = %s AND deleted_at IS NULL", (user["user_id"],))
            if cur.fetchone()["n"] >= MAX_PROJECTS:
                raise HTTPException(status_code=409, detail=f"you can have at most {MAX_PROJECTS} projects")
            cur.execute(
                "INSERT INTO projects (project_id, user_id, name, created_at) VALUES (%s, %s, %s, %s)",
                (project_id, user["user_id"], req.name, deps.utcnow()),
            )
            cur.execute(_PROJECTS + " AND p.project_id = %(id)s", {"user": user["user_id"], "id": project_id})
            return ProjectView(**_project(cur.fetchone()))
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.get("/v1/projects", response_model=ProjectList)
def list_projects(authorization: sessions.Auth = None):
    user_id = deps.authenticate_session(authorization)["user_id"]
    try:
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute(_PROJECTS + " ORDER BY p.created_at DESC", {"user": user_id})
            rows = [ProjectView(**_project(row)) for row in cur.fetchall()]
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return ProjectList(
        projects=rows, stored_bytes=sum(row.stored_bytes for row in rows), quota_bytes=storage_quota_bytes()
    )


@router.get("/v1/projects/{project_id}", response_model=ProjectDetail)
def get_project(project_id: ProjectId, authorization: sessions.Auth = None):
    user_id = deps.authenticate_session(authorization)["user_id"]
    try:
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute(_PROJECTS + " AND p.project_id = %(id)s", {"user": user_id, "id": project_id})
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="no such project")
            cur.execute(
                """
                SELECT x.*, p.name AS project_name FROM project_files x JOIN projects p ON p.project_id = x.project_id
                WHERE x.project_id = %s AND x.deleted_at IS NULL ORDER BY x.created_at DESC
                """,
                (project_id,),
            )
            return ProjectDetail(**_project(row), file_list=[_file(item) for item in cur.fetchall()])
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.patch("/v1/projects/{project_id}", status_code=204)
def rename_project(project_id: ProjectId, req: ProjectRequest, authorization: sessions.Auth = None) -> None:
    user_id = deps.authenticate_session(authorization)["user_id"]
    try:
        with db.connect() as conn, conn.cursor() as cur:
            load_project(cur, project_id, user_id)
            cur.execute("UPDATE projects SET name = %s WHERE project_id = %s", (req.name, project_id))
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


def _delete_objects(bucket: storage.Bucket, keys: list[str]) -> list[bool]:
    def gone(key: str) -> bool:
        try:
            bucket.delete(key)
            return True
        except storage.StorageError as exc:
            print(f"[projects] could not delete an object: {exc}")
            return False

    with ThreadPoolExecutor(DELETE_THREADS) as pool:
        return list(pool.map(gone, keys))


@router.delete("/v1/projects/{project_id}", response_model=Deletion)
def delete_project(project_id: ProjectId, authorization: sessions.Auth = None):
    """Delete a project's files, frames and videos. Repeat until status is "deleted".

    Open to a customer whose rendering was switched off: they may still remove
    their own work. Charges stay, because the ledger is the record of what was
    paid, but the names go.
    """
    user_id = deps.authenticate_session(authorization)["user_id"]
    bucket = deps.render_storage()
    try:
        with db.connect() as conn, conn.cursor() as cur:
            lock_customer(cur, user_id)
            cur.execute("SELECT * FROM projects WHERE project_id = %s AND user_id = %s", (project_id, user_id))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="no such project")
            if row["deleted_at"]:
                return Deletion(status="deleted", objects_left=0)
            if not row["delete_requested_at"]:
                _refuse_if_in_use(cur, "project_id", project_id)
                cur.execute("UPDATE projects SET delete_requested_at = %s WHERE project_id = %s", (deps.utcnow(), project_id))
            conn.commit()

            cur.execute(
                "SELECT file_id AS id, object_key AS key FROM project_files WHERE project_id = %s AND deleted_at IS NULL",
                (project_id,),
            )
            files = cur.fetchall()
            cur.execute(
                """
                SELECT f.frame_id AS id, f.job_id, f.frame_number, j.output_format FROM render_frames f
                JOIN render_jobs j ON j.job_id = f.job_id
                WHERE j.project_id = %s AND f.output_deleted_at IS NULL ORDER BY f.frame_id
                """,
                (project_id,),
            )
            frames = [
                {"id": f["id"], "key": storage.frame_key(f["job_id"], f["frame_number"], f["output_format"])}
                for f in cur.fetchall()
            ]
            # The reads are done. Storage is slow, so no transaction waits on it.
            conn.commit()

            batch = [("file", item) for item in files] + [("frame", item) for item in frames]
            total, batch = len(batch), batch[:DELETE_BATCH]
            results = _delete_objects(bucket, [item["key"] for _, item in batch])
            done = {kind: [item["id"] for (k, item), ok in zip(batch, results, strict=True) if ok and k == kind] for kind in ("file", "frame")}
            now = deps.utcnow()
            cur.execute("UPDATE project_files SET deleted_at = %s, name = '' WHERE file_id = ANY(%s)", (now, done["file"]))
            cur.execute(
                "UPDATE render_frames SET output_deleted_at = %s, output_object_key = NULL WHERE frame_id = ANY(%s)",
                (now, done["frame"]),
            )
            left = total - sum(results)
            if left == 0:
                cur.execute("UPDATE projects SET deleted_at = %s, name = '' WHERE project_id = %s", (now, project_id))
            conn.commit()
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    if not all(results):
        raise HTTPException(
            status_code=503, detail=f"storage did not confirm every deletion, so files are left: {left}. Try again."
        )
    return Deletion(status="deleting" if left else "deleted", objects_left=left)


# ------------------------------------------------------------------ files


def _upload(cur: psycopg.Cursor, row: dict) -> FileUpload:
    """A link for one PUT of exactly the declared size. Call it under lock_customer."""
    now = deps.utcnow()
    ends = now + timedelta(seconds=UPLOAD_LINK_S)
    cur.execute("UPDATE project_files SET upload_expires_at = %s WHERE file_id = %s", (ends, row["file_id"]))
    try:
        url = deps.render_storage().presign_put(
            row["object_key"], UPLOAD_LINK_S, now=now, content_length=row["declared_bytes"]
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return FileUpload(file=_file(row), upload_url=url, upload_expires_at=ends)


def _clear_late_uploads(user_id: str) -> None:
    """Delete again what may have been uploaded after its file was deleted.

    Runs before new space is given out, so nothing has to run in the background
    and one customer can never hold more than their quota.
    """
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT x.file_id, x.object_key FROM project_files x JOIN projects p ON p.project_id = x.project_id
            WHERE p.user_id = %s AND x.deleted_at IS NOT NULL AND x.upload_expires_at <= %s LIMIT %s
            """,
            (user_id, deps.utcnow(), DELETE_BATCH),
        )
        rows = cur.fetchall()
        conn.commit()
        if rows:
            gone = _delete_objects(deps.render_storage(), [row["object_key"] for row in rows])
            cur.execute(
                "UPDATE project_files SET upload_expires_at = NULL WHERE file_id = ANY(%s)",
                ([row["file_id"] for row, ok in zip(rows, gone, strict=True) if ok],),
            )


@router.post("/v1/projects/{project_id}/files", response_model=FileUpload, status_code=201)
def add_file(project_id: ProjectId, req: FileRequest, authorization: sessions.Auth = None):
    """Reserve room for one file and return where to PUT it."""
    user = deps.authenticate_session(authorization)
    deps.require_render_enabled(user)
    deps.rate_limit(create_limit, user["user_id"])
    deps.render_storage()
    file_id = f"fil_{uuid4().hex}"
    try:
        _clear_late_uploads(user["user_id"])
        with db.connect() as conn, conn.cursor() as cur:
            lock_customer(cur, user["user_id"])
            load_project(cur, project_id, user["user_id"])
            cur.execute(
                """
                SELECT COUNT(*) FILTER (WHERE x.project_id = %s AND x.deleted_at IS NULL) AS files,
                       COALESCE(SUM(COALESCE(x.bytes, x.declared_bytes)), 0)::bigint AS used,
                       BOOL_OR(x.deleted_at IS NOT NULL) AS held
                FROM project_files x JOIN projects p ON p.project_id = x.project_id
                WHERE p.user_id = %s AND (x.deleted_at IS NULL OR x.upload_expires_at IS NOT NULL)
                """,
                (project_id, user["user_id"]),
            )
            have = cur.fetchone()
            if have["files"] >= MAX_FILES:
                raise HTTPException(status_code=409, detail=f"a project can have at most {MAX_FILES} files")
            quota = storage_quota_bytes()
            if have["used"] + req.size_bytes > quota:
                raise HTTPException(
                    status_code=413,
                    detail=f"that would pass your {quota // 1024**3} GB of storage; "
                    f"{max(0, quota - have['used']) / 1024**3:.1f} GB is free. "
                    + ("A deleted file frees its space within an hour." if have["held"] else "Delete files you no longer need."),
                )
            cur.execute(
                """
                INSERT INTO project_files (file_id, project_id, name, kind, object_key, declared_bytes, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (file_id, project_id, req.name, req.kind, storage.project_file_key(project_id, file_id), req.size_bytes, deps.utcnow()),
            )
            return _upload(cur, load_file(cur, file_id, user["user_id"]))
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.get("/v1/project-files/{file_id}", response_model=FileView)
def get_file(file_id: FileId, authorization: sessions.Auth = None):
    user_id = deps.authenticate_session(authorization)["user_id"]
    try:
        with db.connect() as conn, conn.cursor() as cur:
            return _file(load_file(cur, file_id, user_id))
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.post("/v1/project-files/{file_id}/upload-url", response_model=FileUpload)
def new_upload_url(file_id: FileId, authorization: sessions.Auth = None):
    """A fresh link for an upload that did not finish.

    Never for a finished one. A new PUT would change the file under jobs that
    already use it, and half an animation would show a different scene.
    """
    user = deps.authenticate_session(authorization)
    deps.require_render_enabled(user)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            lock_customer(cur, user["user_id"])
            row = load_file(cur, file_id, user["user_id"])
            if row["uploaded_at"]:
                raise HTTPException(status_code=409, detail="that file is already uploaded; add a new file instead")
            return _upload(cur, row)
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.post("/v1/project-files/{file_id}/uploaded", response_model=FileView)
def confirm_file(file_id: FileId, authorization: sessions.Auth = None):
    """Measure the upload and make the file usable. Safe to repeat."""
    user = deps.authenticate_session(authorization)
    deps.require_render_enabled(user)
    bucket = deps.render_storage()
    try:
        with db.connect() as conn, conn.cursor() as cur:
            row = load_file(cur, file_id, user["user_id"])
        if row["uploaded_at"]:
            return _file(row)
        try:
            size = bucket.head(row["object_key"])
            start = bucket.head_prefix(row["object_key"], 8) if size and row["kind"] == "blend" else b""
        except storage.StorageError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if not size:
            raise HTTPException(status_code=409, detail="the file has not arrived in storage; upload it again")
        # The link is signed for one exact size, so this only fails if the
        # storage does not enforce that. The quota counted the declared size.
        if size != row["declared_bytes"]:
            raise HTTPException(
                status_code=409, detail=f"storage holds {size} bytes but the file has {row['declared_bytes']}; upload it again"
            )
        if row["kind"] == "blend" and not start.startswith(BLEND_MAGIC):
            raise HTTPException(status_code=422, detail="that is not a Blender project file")
        with db.connect() as conn, conn.cursor() as cur:
            lock_customer(cur, user["user_id"])
            load_file(cur, file_id, user["user_id"])
            cur.execute(
                "UPDATE project_files SET bytes = %s, uploaded_at = %s WHERE file_id = %s AND uploaded_at IS NULL",
                (size, deps.utcnow(), file_id),
            )
            return _file(load_file(cur, file_id, user["user_id"]))
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.delete("/v1/project-files/{file_id}", status_code=204)
def delete_file(file_id: FileId, authorization: sessions.Auth = None) -> None:
    """Delete one file. Frames already made from it stay."""
    user_id = deps.authenticate_session(authorization)["user_id"]
    bucket = deps.render_storage()
    try:
        with db.connect() as conn, conn.cursor() as cur:
            lock_customer(cur, user_id)
            row = load_file(cur, file_id, user_id, deleting=True)
            _refuse_if_in_use(cur, "source_file_id", file_id)
            cur.execute("UPDATE project_files SET delete_requested_at = %s WHERE file_id = %s", (deps.utcnow(), file_id))
        if not all(_delete_objects(bucket, [row["object_key"]])):
            raise HTTPException(status_code=503, detail="storage did not confirm the deletion. Try again.")
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute("UPDATE project_files SET deleted_at = %s, name = '' WHERE file_id = %s", (deps.utcnow(), file_id))
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
