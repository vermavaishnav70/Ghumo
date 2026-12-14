from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Sequence
from pathlib import Path
import random
import sqlite3
import threading
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    SerializerProtocol,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer


_ALLOWED_TRIP_SCHEMA_MODULES: tuple[tuple[str, str], ...] = (
    ("app.schemas.trips", "Activity"),
    ("app.schemas.trips", "BookingAssistanceState"),
    ("app.schemas.trips", "BookingLinkItem"),
    ("app.schemas.trips", "CostBreakdown"),
    ("app.schemas.trips", "DayPlan"),
    ("app.schemas.trips", "FlightOption"),
    ("app.schemas.trips", "GuardrailEvent"),
    ("app.schemas.trips", "GuardrailReport"),
    ("app.schemas.trips", "StayOption"),
    ("app.schemas.trips", "TransportOption"),
    ("app.schemas.trips", "TripEditRequest"),
    ("app.schemas.trips", "TripPlanData"),
    ("app.schemas.trips", "TripPlanMeta"),
    ("app.schemas.trips", "TripPlanRequest"),
    ("app.schemas.trips", "ValidationItem"),
    ("app.schemas.trips", "ValidationReport"),
    ("app.schemas.trips", "WorkflowCheckpoint"),
)


class SqliteCheckpointSaver(BaseCheckpointSaver[str]):
    """Lightweight stdlib sqlite3 checkpoint saver compatible with LangGraph 1.x."""

    def __init__(
        self,
        db_path: str = ":memory:",
        *,
        serde: SerializerProtocol | None = None,
    ) -> None:
        resolved_serde = serde or JsonPlusSerializer(
            allowed_msgpack_modules=_ALLOWED_TRIP_SCHEMA_MODULES
        )
        super().__init__(serde=resolved_serde)
        self._db_path = db_path or ":memory:"
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS checkpoints (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    checkpoint_id TEXT NOT NULL,
                    parent_checkpoint_id TEXT,
                    type TEXT NOT NULL,
                    checkpoint BLOB NOT NULL,
                    meta_type TEXT NOT NULL,
                    metadata BLOB NOT NULL,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
                );
                CREATE TABLE IF NOT EXISTS checkpoint_blobs (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    channel TEXT NOT NULL,
                    version TEXT NOT NULL,
                    type TEXT NOT NULL,
                    blob BLOB NOT NULL,
                    PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
                );
                CREATE TABLE IF NOT EXISTS checkpoint_writes (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    checkpoint_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    idx INTEGER NOT NULL,
                    channel TEXT NOT NULL,
                    type TEXT NOT NULL,
                    value BLOB NOT NULL,
                    task_path TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                );
                """
            )
            self._conn.commit()

    def _load_blobs_locked(
        self,
        thread_id: str,
        checkpoint_ns: str,
        versions: ChannelVersions,
    ) -> dict[str, Any]:
        channel_values: dict[str, Any] = {}
        for channel, version in versions.items():
            row = self._conn.execute(
                """
                SELECT type, blob FROM checkpoint_blobs
                WHERE thread_id = ? AND checkpoint_ns = ? AND channel = ? AND version = ?
                """,
                (thread_id, checkpoint_ns, channel, str(version)),
            ).fetchone()
            if row is not None and row[0] != "empty":
                channel_values[channel] = self.serde.loads_typed((row[0], bytes(row[1])))
        return channel_values

    def _load_pending_writes_locked(
        self,
        thread_id: str,
        checkpoint_ns: str,
        checkpoint_id: str,
    ) -> list[tuple[str, str, Any]]:
        rows = self._conn.execute(
            """
            SELECT task_id, channel, type, value FROM checkpoint_writes
            WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
            ORDER BY idx ASC
            """,
            (thread_id, checkpoint_ns, checkpoint_id),
        ).fetchall()
        return [
            (task_id, channel, self.serde.loads_typed((val_type, bytes(val_blob))))
            for task_id, channel, val_type, val_blob in rows
        ]

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id: str = config["configurable"]["thread_id"]
        checkpoint_ns: str = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = get_checkpoint_id(config)

        with self._lock:
            if checkpoint_id:
                row = self._conn.execute(
                    """
                    SELECT checkpoint_id, parent_checkpoint_id, type, checkpoint, meta_type, metadata
                    FROM checkpoints
                    WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
                    """,
                    (thread_id, checkpoint_ns, checkpoint_id),
                ).fetchone()
                resolved_config = config
            else:
                row = self._conn.execute(
                    """
                    SELECT checkpoint_id, parent_checkpoint_id, type, checkpoint, meta_type, metadata
                    FROM checkpoints
                    WHERE thread_id = ? AND checkpoint_ns = ?
                    ORDER BY checkpoint_id DESC
                    LIMIT 1
                    """,
                    (thread_id, checkpoint_ns),
                ).fetchone()
                if row is None:
                    return None
                resolved_config = {
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": row[0],
                    }
                }

            if row is None:
                return None

            cid, parent_cid, cp_type, cp_blob, meta_type, meta_blob = row
            checkpoint_data: Checkpoint = self.serde.loads_typed((cp_type, bytes(cp_blob)))
            metadata_data: CheckpointMetadata = self.serde.loads_typed((meta_type, bytes(meta_blob)))
            channel_values = self._load_blobs_locked(
                thread_id, checkpoint_ns, checkpoint_data["channel_versions"]
            )
            pending_writes = self._load_pending_writes_locked(thread_id, checkpoint_ns, cid)

        return CheckpointTuple(
            config=resolved_config,
            checkpoint={
                **checkpoint_data,
                "channel_values": channel_values,
            },
            metadata=metadata_data,
            pending_writes=pending_writes,
            parent_config=(
                {
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": parent_cid,
                    }
                }
                if parent_cid
                else None
            ),
        )

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        query = (
            "SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, "
            "type, checkpoint, meta_type, metadata FROM checkpoints WHERE 1=1"
        )
        params: list[Any] = []
        if config:
            configurable = config.get("configurable", {})
            if "thread_id" in configurable:
                query += " AND thread_id = ?"
                params.append(configurable["thread_id"])
            if "checkpoint_ns" in configurable:
                query += " AND checkpoint_ns = ?"
                params.append(configurable["checkpoint_ns"])
            if "checkpoint_id" in configurable:
                query += " AND checkpoint_id = ?"
                params.append(configurable["checkpoint_id"])
        if before and (before_id := get_checkpoint_id(before)):
            query += " AND checkpoint_id < ?"
            params.append(before_id)
        query += " ORDER BY checkpoint_id DESC"

        with self._lock:
            rows = self._conn.execute(query, tuple(params)).fetchall()

        yielded = 0
        for thread_id, checkpoint_ns, cid, parent_cid, cp_type, cp_blob, meta_type, meta_blob in rows:
            metadata_data: CheckpointMetadata = self.serde.loads_typed((meta_type, bytes(meta_blob)))
            if filter and not all(metadata_data.get(k) == v for k, v in filter.items()):
                continue
            if limit is not None and yielded >= limit:
                break
            checkpoint_data: Checkpoint = self.serde.loads_typed((cp_type, bytes(cp_blob)))
            with self._lock:
                channel_values = self._load_blobs_locked(
                    thread_id, checkpoint_ns, checkpoint_data["channel_versions"]
                )
                pending_writes = self._load_pending_writes_locked(thread_id, checkpoint_ns, cid)
            yielded += 1
            yield CheckpointTuple(
                config={
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": cid,
                    }
                },
                checkpoint={
                    **checkpoint_data,
                    "channel_values": channel_values,
                },
                metadata=metadata_data,
                parent_config=(
                    {
                        "configurable": {
                            "thread_id": thread_id,
                            "checkpoint_ns": checkpoint_ns,
                            "checkpoint_id": parent_cid,
                        }
                    }
                    if parent_cid
                    else None
                ),
                pending_writes=pending_writes,
            )

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        c = checkpoint.copy()
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        parent_checkpoint_id = config["configurable"].get("checkpoint_id")
        values: dict[str, Any] = c.pop("channel_values")  # type: ignore[misc]

        cp_type, cp_blob = self.serde.dumps_typed(c)
        meta_type, meta_blob = self.serde.dumps_typed(
            get_checkpoint_metadata(config, metadata)
        )

        with self._lock:
            for channel, version in new_versions.items():
                if channel in values:
                    b_type, b_blob = self.serde.dumps_typed(values[channel])
                else:
                    b_type, b_blob = ("empty", b"")
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO checkpoint_blobs
                    (thread_id, checkpoint_ns, channel, version, type, blob)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (thread_id, checkpoint_ns, channel, str(version), b_type, b_blob),
                )

            self._conn.execute(
                """
                INSERT OR REPLACE INTO checkpoints
                (thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                 type, checkpoint, meta_type, metadata)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    thread_id,
                    checkpoint_ns,
                    checkpoint["id"],
                    parent_checkpoint_id,
                    cp_type,
                    cp_blob,
                    meta_type,
                    meta_blob,
                ),
            )
            self._conn.commit()

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = config["configurable"]["checkpoint_id"]

        with self._lock:
            for idx, (channel, value) in enumerate(writes):
                mapped_idx = WRITES_IDX_MAP.get(channel, idx)
                if mapped_idx >= 0:
                    exists = self._conn.execute(
                        """
                        SELECT 1 FROM checkpoint_writes
                        WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
                          AND task_id = ? AND idx = ?
                        """,
                        (thread_id, checkpoint_ns, checkpoint_id, task_id, mapped_idx),
                    ).fetchone()
                    if exists is not None:
                        continue

                val_type, val_blob = self.serde.dumps_typed(value)
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO checkpoint_writes
                    (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, value, task_path)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        thread_id,
                        checkpoint_ns,
                        checkpoint_id,
                        task_id,
                        mapped_idx,
                        channel,
                        val_type,
                        val_blob,
                        task_path,
                    ),
                )
            self._conn.commit()

    def delete_thread(self, thread_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM checkpoints WHERE thread_id = ?", (thread_id,))
            self._conn.execute("DELETE FROM checkpoint_blobs WHERE thread_id = ?", (thread_id,))
            self._conn.execute("DELETE FROM checkpoint_writes WHERE thread_id = ?", (thread_id,))
            self._conn.commit()

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return self.get_tuple(config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        for item in self.list(config, filter=filter, before=before, limit=limit):
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return self.put(config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self.put_writes(config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id: str) -> None:
        self.delete_thread(thread_id)

    def get_next_version(self, current: str | None, channel: None) -> str:
        if current is None:
            current_v = 0
        elif isinstance(current, int):
            current_v = current
        else:
            current_v = int(str(current).split(".")[0])
        next_v = current_v + 1
        next_h = random.random()
        return f"{next_v:032}.{next_h:016}"
