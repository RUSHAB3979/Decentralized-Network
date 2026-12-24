"""Which machines are big enough for a render.

A render asks for a minimum amount of graphics memory. Zero means any machine,
including one with no usable graphics card.

A card's size alone is not enough. Blender falls back to the processor without
an error when it cannot use the card, so a machine only counts as having a GPU
when its agent reports the device Blender itself listed. Both facts are the
machine's own word: they place work, they do not prove anything.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

import psycopg
from fastapi import APIRouter, Query
from pydantic import BaseModel

from orchestrator import db, deps, sessions
from orchestrator.liveness import liveness

router = APIRouter()

GPU_DEVICES = {"OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"}
# In thousands, not 1024s. Drivers report a little less than the box says: an
# RTX 4090 has 24564 MB, and 24 * 1024 would quietly leave it out.
SIZES_MB = (0, 8_000, 12_000, 16_000, 24_000)


class MachineCount(BaseModel):
    min_vram_mb: int
    online: int


class MachineCounts(BaseModel):
    blender_version: str
    sizes: list[MachineCount]


def usable_vram_mb(node: dict) -> int:
    """Graphics memory Blender can use here, or 0. The one definition of size."""
    return (node["vram_total_mb"] or 0) if node["render_device"] in GPU_DEVICES else 0


def online(cur: psycopg.Cursor, blender_version: str, now: datetime) -> list[int]:
    """Usable memory of every approved machine that is online with this Blender.

    Busy machines are included, because they will be free later.
    """
    cur.execute(
        """
        SELECT vram_total_mb, render_device, last_heartbeat_at FROM provider_nodes
        WHERE accepts_work AND render_eligible
          AND split_part(blender_version, '.', 1) = split_part(%(v)s, '.', 1)
          AND split_part(blender_version, '.', 2) = split_part(%(v)s, '.', 2)
        """,
        {"v": blender_version},
    )
    return [
        usable_vram_mb(row) for row in cur.fetchall()
        if liveness(row["last_heartbeat_at"], now, deps.ttl()) == "online"
    ]


@router.get("/v1/render/machines", response_model=MachineCounts)
def count_machines(
    blender_version: Annotated[str, Query(pattern=r"^\d{1,2}\.\d{1,2}(\.\d{1,2})?$")],
    authorization: sessions.Auth = None,
):
    """How many machines could take a render now, by size. Names no machine."""
    deps.authenticate_session(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            found = online(cur, blender_version, deps.utcnow())
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return MachineCounts(
        blender_version=blender_version,
        sizes=[MachineCount(min_vram_mb=size, online=sum(vram >= size for vram in found)) for size in SIZES_MB],
    )
