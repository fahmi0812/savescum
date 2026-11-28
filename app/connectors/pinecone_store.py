from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Literal

import httpx

from app.config import PINECONE_INDEX_NAME, RuntimePaths, get_runtime_mode
from app.connectors.embeddings import cosine_similarity
from app.connectors.gateway import SpritesGatewayClient
from app.models import DecidedBy, LessonStatus, TraumaRecord


class PineconeTraumaStore:
    """Pinecone primary semantic store & transfer index via Sprites Gateway or local JSON."""

    def __init__(
        self,
        paths: RuntimePaths,
        gateway: SpritesGatewayClient | None = None,
        index_name: str = PINECONE_INDEX_NAME,
        runtime_mode: Literal["live", "local"] | None = None,
        timeout_seconds: float = 5.0,
        fetch_backoff_seconds: tuple[float, ...] = (0.15, 0.35, 0.70),
    ) -> None:
        self.paths = paths
        self.gateway = gateway or SpritesGatewayClient(runtime_mode=runtime_mode)
        self.index_name = index_name
        self.runtime_mode: Literal["live", "local"] = runtime_mode or paths.runtime_mode or get_runtime_mode()
        self.timeout_seconds = timeout_seconds
        self.fetch_backoff_seconds = fetch_backoff_seconds
        self.local_db_path: Path = paths.external_store_dir / "pinecone_local.json"
        self.simulate_query_eventual_consistency_empty: bool = False
        self.last_error: str | None = None
        self.last_status_code: int | None = None
        self.called_paths: list[str] = []

    def upsert_path(self) -> str:
        return f"indexes/{self.index_name}/vectors/upsert"

    def query_path(self) -> str:
        # Exact Fly.io Sprites Pinecone path (NOT vectors/query)
        return f"indexes/{self.index_name}/query"

    def fetch_path(self) -> str:
        return f"indexes/{self.index_name}/vectors/fetch"

    def update_path(self) -> str:
        return f"indexes/{self.index_name}/vectors/update"

    def _load_local_db(self) -> dict[str, dict[str, dict[str, Any]]]:
        if not self.local_db_path.exists():
            return {}
        try:
            data = json.loads(self.local_db_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_local_db(self, data: dict[str, dict[str, dict[str, Any]]]) -> None:
        self.local_db_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.local_db_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.local_db_path)

    @staticmethod
    def _record_to_metadata(record: TraumaRecord) -> dict[str, Any]:
        return {
            "trauma_id": record.trauma_id,
            "namespace": record.namespace,
            "run_id": record.run_id,
            "scenario_id": record.scenario_id,
            "timeline": record.timeline,
            "slot_id": record.slot_id,
            "banned_action": record.banned_action,
            "script_sha256": record.script_sha256,
            "failure_signature": list(record.failure_signature),
            "lesson_status": record.lesson_status.value,
            "decided_by": record.decided_by.value,
            "dead_self_letter": record.dead_self_letter,
            "rationale": record.rationale,
            "valid_from": record.valid_from,
            "updated_at": record.updated_at,
            "supersedes_override_id": record.supersedes_override_id or "",
            "superseded_reason": record.superseded_reason or "",
            "box_file_id": record.box_file_id or "",
            "box_filename": record.box_filename or "",
            "store_mode": record.store_mode,
        }

    @staticmethod
    def _metadata_to_record(
        trauma_id: str,
        namespace: str,
        metadata: dict[str, Any],
        values: list[float] | None = None,
    ) -> TraumaRecord:
        status_raw = str(metadata.get("lesson_status", LessonStatus.ACTIVE.value))
        try:
            lesson_status = LessonStatus(status_raw)
        except ValueError:
            lesson_status = LessonStatus.ACTIVE

        decided_raw = str(metadata.get("decided_by", DecidedBy.NONE.value))
        try:
            decided_by = DecidedBy(decided_raw)
        except ValueError:
            decided_by = DecidedBy.NONE

        return TraumaRecord(
            trauma_id=str(metadata.get("trauma_id") or trauma_id),
            namespace=str(metadata.get("namespace") or namespace),
            run_id=str(metadata.get("run_id") or ""),
            scenario_id=str(metadata.get("scenario_id") or ""),
            timeline=int(metadata.get("timeline") or 1),
            slot_id=str(metadata.get("slot_id") or ""),
            banned_action=str(metadata.get("banned_action") or ""),
            script_sha256=str(metadata.get("script_sha256") or ""),
            failure_signature=list(metadata.get("failure_signature") or []),
            lesson_status=lesson_status,
            decided_by=decided_by,
            dead_self_letter=str(metadata.get("dead_self_letter") or ""),
            rationale=str(metadata.get("rationale") or ""),
            valid_from=str(metadata.get("valid_from") or ""),
            updated_at=str(metadata.get("updated_at") or metadata.get("valid_from") or ""),
            supersedes_override_id=metadata.get("supersedes_override_id") or None,
            superseded_reason=metadata.get("superseded_reason") or None,
            box_file_id=metadata.get("box_file_id") or None,
            box_filename=metadata.get("box_filename") or None,
            store_mode=str(metadata.get("store_mode") or "PINECONE_AND_BOX"),
            vector=list(values or []),
        )

    async def upsert_trauma(self, record: TraumaRecord) -> bool:
        path = self.upsert_path()
        self.called_paths.append(f"POST {path}")
        meta = self._record_to_metadata(record)

        if self.runtime_mode == "local":
            db = self._load_local_db()
            ns_bucket = db.setdefault(record.namespace, {})
            ns_bucket[record.trauma_id] = {
                "id": record.trauma_id,
                "values": list(record.vector),
                "metadata": meta,
            }
            self._save_local_db(db)
            self.last_error = None
            self.last_status_code = 200
            return True

        conn_id = await self.gateway.get_connection_id("pinecone")
        if not conn_id:
            self.last_error = "PINECONE_CONN_MISSING"
            return False

        url = self.gateway.build_url("pinecone", conn_id, path)
        payload = {
            "namespace": record.namespace,
            "vectors": [
                {
                    "id": record.trauma_id,
                    "values": list(record.vector),
                    "metadata": meta,
                }
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    url,
                    json=payload,
                    headers=self.gateway.sanitize_headers({"Content-Type": "application/json"}),
                )
            self.last_status_code = resp.status_code
            if resp.status_code in (200, 201):
                self.last_error = None
                return True
            self.last_error = f"HTTP_{resp.status_code}"
            return False
        except Exception as exc:
            self.last_error = type(exc).__name__
            return False

    async def fetch_by_ids(self, namespace: str, ids: list[str]) -> list[TraumaRecord]:
        if not ids:
            return []
        path = self.fetch_path()
        self.called_paths.append(f"GET {path}")

        if self.runtime_mode == "local":
            db = self._load_local_db()
            ns_bucket = db.get(namespace, {})
            records: list[TraumaRecord] = []
            for tid in ids:
                item = ns_bucket.get(tid)
                if item:
                    records.append(
                        self._metadata_to_record(
                            tid,
                            namespace,
                            item.get("metadata") or {},
                            item.get("values") or [],
                        )
                    )
            self.last_status_code = 200
            self.last_error = None
            return records

        conn_id = await self.gateway.get_connection_id("pinecone")
        if not conn_id:
            self.last_error = "PINECONE_CONN_MISSING"
            return []

        url = self.gateway.build_url("pinecone", conn_id, path)
        attempts = len(self.fetch_backoff_seconds) + 1
        for attempt in range(attempts):
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    resp = await client.get(
                        url,
                        params=[("namespace", namespace), *[("ids", tid) for tid in ids]],
                        headers=self.gateway.sanitize_headers({"Accept": "application/json"}),
                    )
                self.last_status_code = resp.status_code
                if resp.status_code == 200:
                    body = resp.json()
                    vectors = body.get("vectors") or {}
                    out: list[TraumaRecord] = []
                    for tid, vec_obj in vectors.items():
                        if isinstance(vec_obj, dict):
                            out.append(
                                self._metadata_to_record(
                                    tid,
                                    namespace,
                                    vec_obj.get("metadata") or {},
                                    vec_obj.get("values") or [],
                                )
                            )
                    if out or attempt == attempts - 1:
                        self.last_error = None
                        return out
                else:
                    self.last_error = f"HTTP_{resp.status_code}"
                    if resp.status_code == 403:
                        return []
            except Exception as exc:
                self.last_error = type(exc).__name__

            if attempt < len(self.fetch_backoff_seconds):
                await asyncio.sleep(self.fetch_backoff_seconds[attempt])

        return []

    async def query_similar(
        self,
        namespace: str,
        scenario_id: str,
        vector: list[float],
        top_k: int = 5,
        allowed_statuses: set[LessonStatus] | None = None,
    ) -> list[tuple[TraumaRecord, float]]:
        path = self.query_path()
        self.called_paths.append(f"POST {path}")
        statuses = allowed_statuses or {LessonStatus.ACTIVE, LessonStatus.VERIFIED_BAN}
        status_values = {s.value for s in statuses}

        if self.runtime_mode == "local":
            if self.simulate_query_eventual_consistency_empty:
                self.last_status_code = 200
                self.last_error = None
                return []
            db = self._load_local_db()
            ns_bucket = db.get(namespace, {})
            matches: list[tuple[TraumaRecord, float]] = []
            for tid, item in ns_bucket.items():
                meta = item.get("metadata") or {}
                if scenario_id and meta.get("scenario_id") != scenario_id:
                    continue
                if meta.get("lesson_status") not in status_values:
                    continue
                rec_vec = item.get("values") or []
                score = cosine_similarity(vector, rec_vec)
                rec = self._metadata_to_record(tid, namespace, meta, rec_vec)
                matches.append((rec, score))
            matches.sort(key=lambda pair: pair[1], reverse=True)
            self.last_status_code = 200
            self.last_error = None
            return matches[:top_k]

        conn_id = await self.gateway.get_connection_id("pinecone")
        if not conn_id:
            self.last_error = "PINECONE_CONN_MISSING"
            return []

        url = self.gateway.build_url("pinecone", conn_id, path)
        flt: dict[str, Any] = {
            "lesson_status": {"$in": sorted(status_values)},
        }
        if scenario_id:
            flt["scenario_id"] = {"$eq": scenario_id}
        payload = {
            "namespace": namespace,
            "vector": list(vector),
            "topK": top_k,
            "includeMetadata": True,
            "includeValues": True,
            "filter": flt,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    url,
                    json=payload,
                    headers=self.gateway.sanitize_headers({"Content-Type": "application/json"}),
                )
            self.last_status_code = resp.status_code
            if resp.status_code != 200:
                self.last_error = f"HTTP_{resp.status_code}"
                return []
            body = resp.json()
            raw_matches = body.get("matches") or []
            out: list[tuple[TraumaRecord, float]] = []
            for m in raw_matches:
                if not isinstance(m, dict):
                    continue
                tid = str(m.get("id") or "")
                score = float(m.get("score") or 0.0)
                rec = self._metadata_to_record(
                    tid,
                    namespace,
                    m.get("metadata") or {},
                    m.get("values") or [],
                )
                out.append((rec, score))
            self.last_error = None
            return out
        except Exception as exc:
            self.last_error = type(exc).__name__
            return []

    async def update_status(
        self,
        namespace: str,
        trauma_id: str,
        lesson_status: LessonStatus,
        extra_meta: dict[str, Any] | None = None,
    ) -> bool:
        path = self.update_path()
        self.called_paths.append(f"POST {path}")
        set_metadata: dict[str, Any] = {"lesson_status": lesson_status.value}
        if extra_meta:
            set_metadata.update(extra_meta)

        if self.runtime_mode == "local":
            db = self._load_local_db()
            ns_bucket = db.get(namespace, {})
            if trauma_id not in ns_bucket:
                return False
            meta = ns_bucket[trauma_id].setdefault("metadata", {})
            meta.update(set_metadata)
            self._save_local_db(db)
            self.last_status_code = 200
            self.last_error = None
            return True

        conn_id = await self.gateway.get_connection_id("pinecone")
        if not conn_id:
            self.last_error = "PINECONE_CONN_MISSING"
            return False

        url = self.gateway.build_url("pinecone", conn_id, path)
        payload = {
            "id": trauma_id,
            "namespace": namespace,
            "setMetadata": set_metadata,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    url,
                    json=payload,
                    headers=self.gateway.sanitize_headers({"Content-Type": "application/json"}),
                )
            self.last_status_code = resp.status_code
            if resp.status_code == 200:
                self.last_error = None
                return True
            self.last_error = f"HTTP_{resp.status_code}"
            return False
        except Exception as exc:
            self.last_error = type(exc).__name__
            return False
