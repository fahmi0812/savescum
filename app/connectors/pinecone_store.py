from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import httpx

from app.config import PINECONE_INDEX_NAME, RuntimePaths, get_runtime_mode
from app.connectors.embeddings import cosine_similarity
from app.connectors.gateway import SpritesGatewayClient
from app.models import DecidedBy, LessonStatus, ResumePointer, TraumaRecord


CONTROL_NAMESPACE: str = "__savescum_control__"
CONTROL_VECTOR_64: list[float] = [1.0] + [0.0] * 63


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
        self._use_documents_api: bool = False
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

    def documents_upsert_path(self, namespace: str) -> str:
        return f"indexes/{self.index_name}/namespaces/{namespace}/documents/upsert"

    def documents_search_path(self, namespace: str) -> str:
        return f"indexes/{self.index_name}/namespaces/{namespace}/documents/search"

    def documents_fetch_path(self, namespace: str) -> str:
        return f"indexes/{self.index_name}/namespaces/{namespace}/documents/fetch"

    def documents_update_path(self, namespace: str) -> str:
        return f"indexes/{self.index_name}/namespaces/{namespace}/documents/update"

    def _documents_headers(self) -> dict[str, str]:
        return self.gateway.sanitize_headers(
            {
                "Content-Type": "application/json",
                "X-Pinecone-Api-Version": "2026-07",
            }
        )

    @staticmethod
    def _format_http_error(resp: httpx.Response) -> str:
        snippet = (resp.text or "")[:180]
        if snippet:
            return f"HTTP_{resp.status_code}:{snippet}"
        return f"HTTP_{resp.status_code}"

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

    @staticmethod
    def _sanitize_doc_fields(fields: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, val in fields.items():
            if not key or key.startswith("_") or key.startswith("$"):
                continue
            if val is None:
                continue
            if isinstance(val, bool):
                out[key] = val
            elif isinstance(val, (int, float)):
                out[key] = val
            elif isinstance(val, str):
                out[key] = val
            elif isinstance(val, list):
                str_items = [str(item) for item in val if item is not None]
                if str_items:
                    out[key] = str_items
        return out

    @classmethod
    def _record_to_document(cls, record: TraumaRecord) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "_id": record.trauma_id,
            **cls._sanitize_doc_fields(cls._record_to_metadata(record)),
        }
        if record.vector:
            doc["embedding"] = [float(x) for x in record.vector]
        return doc

    @staticmethod
    def _document_to_metadata_and_vector(doc_obj: dict[str, Any]) -> tuple[dict[str, Any], list[float]]:
        fields_obj = doc_obj.get("fields")
        if isinstance(fields_obj, dict):
            merged: dict[str, Any] = {
                **fields_obj,
                **{k: v for k, v in doc_obj.items() if k != "fields"},
            }
        else:
            merged = dict(doc_obj)

        raw_vec = merged.get("embedding") or merged.get("values") or []
        values = [float(x) for x in raw_vec] if isinstance(raw_vec, list) else []
        meta = {
            k: v
            for k, v in merged.items()
            if k not in {"_id", "_score", "id", "score", "embedding", "values"}
        }
        return meta, values

    async def _documents_upsert(
        self,
        conn_id: str,
        namespace: str,
        documents: list[dict[str, Any]],
    ) -> bool:
        doc_path = self.documents_upsert_path(namespace)
        self.called_paths.append(f"POST {doc_path}")
        url = self.gateway.build_url("pinecone", conn_id, doc_path)
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    url,
                    json={"documents": documents},
                    headers=self._documents_headers(),
                )
            self.last_status_code = resp.status_code
            if resp.status_code in (200, 201, 202):
                self.last_error = None
                return True
            self.last_error = self._format_http_error(resp)
            return False
        except Exception as exc:
            self.last_error = type(exc).__name__
            return False

    async def upsert_trauma(self, record: TraumaRecord) -> bool:
        meta = self._record_to_metadata(record)

        if self.runtime_mode == "local":
            path = self.upsert_path()
            self.called_paths.append(f"POST {path}")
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

        if not self._use_documents_api:
            path = self.upsert_path()
            self.called_paths.append(f"POST {path}")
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
                if resp.status_code == 400:
                    self._use_documents_api = True
                else:
                    self.last_error = self._format_http_error(resp)
                    return False
            except Exception as exc:
                self.last_error = type(exc).__name__
                return False

        return await self._documents_upsert(
            conn_id=conn_id,
            namespace=record.namespace,
            documents=[self._record_to_document(record)],
        )

    async def _fetch_raw_by_ids(
        self,
        namespace: str,
        ids: list[str],
        *,
        retry_on_empty: bool = True,
    ) -> list[tuple[str, dict[str, Any], list[float]]]:
        if not ids:
            return []

        if self.runtime_mode == "local":
            path = self.fetch_path()
            self.called_paths.append(f"GET {path}")
            db = self._load_local_db()
            ns_bucket = db.get(namespace, {})
            out_local: list[tuple[str, dict[str, Any], list[float]]] = []
            for tid in ids:
                item = ns_bucket.get(tid)
                if item:
                    out_local.append(
                        (
                            tid,
                            dict(item.get("metadata") or {}),
                            list(item.get("values") or []),
                        )
                    )
            self.last_status_code = 200
            self.last_error = None
            return out_local

        conn_id = await self.gateway.get_connection_id("pinecone")
        if not conn_id:
            self.last_error = "PINECONE_CONN_MISSING"
            return []

        attempts = (len(self.fetch_backoff_seconds) + 1) if retry_on_empty else 1
        for attempt in range(attempts):
            if not self._use_documents_api:
                legacy_path = self.fetch_path()
                self.called_paths.append(f"GET {legacy_path}")
                legacy_url = self.gateway.build_url("pinecone", conn_id, legacy_path)
                try:
                    async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                        resp = await client.get(
                            legacy_url,
                            params=[("namespace", namespace), *[("ids", tid) for tid in ids]],
                            headers=self.gateway.sanitize_headers({"Accept": "application/json"}),
                        )
                    self.last_status_code = resp.status_code
                    if resp.status_code == 200:
                        body = resp.json()
                        vectors = body.get("vectors") or {}
                        out: list[tuple[str, dict[str, Any], list[float]]] = []
                        for tid, vec_obj in vectors.items():
                            if isinstance(vec_obj, dict):
                                out.append(
                                    (
                                        tid,
                                        dict(vec_obj.get("metadata") or {}),
                                        list(vec_obj.get("values") or []),
                                    )
                                )
                        if out or attempt == attempts - 1:
                            self.last_error = None
                            return out
                    elif resp.status_code == 400:
                        self._use_documents_api = True
                    else:
                        self.last_error = self._format_http_error(resp)
                        if resp.status_code == 403:
                            return []
                except Exception as exc:
                    self.last_error = type(exc).__name__

            if self._use_documents_api:
                doc_path = self.documents_fetch_path(namespace)
                self.called_paths.append(f"POST {doc_path}")
                doc_url = self.gateway.build_url("pinecone", conn_id, doc_path)
                try:
                    async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                        resp = await client.post(
                            doc_url,
                            json={"ids": ids, "include_fields": ["*"]},
                            headers=self._documents_headers(),
                        )
                    self.last_status_code = resp.status_code
                    if resp.status_code == 200:
                        body = resp.json()
                        documents = body.get("documents") or {}
                        out_docs: list[tuple[str, dict[str, Any], list[float]]] = []
                        for tid, doc_obj in documents.items():
                            if isinstance(doc_obj, dict):
                                meta, values = self._document_to_metadata_and_vector(doc_obj)
                                out_docs.append(
                                    (str(doc_obj.get("_id") or tid), meta, values)
                                )
                        if out_docs or attempt == attempts - 1:
                            self.last_error = None
                            return out_docs
                    else:
                        self.last_error = self._format_http_error(resp)
                        if resp.status_code == 403:
                            return []
                except Exception as exc:
                    self.last_error = type(exc).__name__

            if attempt < attempts - 1 and attempt < len(self.fetch_backoff_seconds):
                await asyncio.sleep(self.fetch_backoff_seconds[attempt])

        return []

    async def fetch_by_ids(self, namespace: str, ids: list[str]) -> list[TraumaRecord]:
        raw_docs = await self._fetch_raw_by_ids(namespace, ids, retry_on_empty=True)
        return [
            self._metadata_to_record(tid, namespace, meta, values)
            for tid, meta, values in raw_docs
        ]

    async def _query_raw_similar(
        self,
        namespace: str,
        vector: list[float],
        top_k: int = 5,
        flt: dict[str, Any] | None = None,
    ) -> list[tuple[str, float, dict[str, Any], list[float]]]:
        conn_id = await self.gateway.get_connection_id("pinecone")
        if not conn_id:
            self.last_error = "PINECONE_CONN_MISSING"
            return []

        if not self._use_documents_api:
            legacy_path = self.query_path()
            self.called_paths.append(f"POST {legacy_path}")
            legacy_url = self.gateway.build_url("pinecone", conn_id, legacy_path)
            legacy_payload: dict[str, Any] = {
                "namespace": namespace,
                "vector": list(vector),
                "topK": top_k,
                "includeMetadata": True,
                "includeValues": True,
            }
            if flt:
                legacy_payload["filter"] = flt
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    resp = await client.post(
                        legacy_url,
                        json=legacy_payload,
                        headers=self.gateway.sanitize_headers({"Content-Type": "application/json"}),
                    )
                self.last_status_code = resp.status_code
                if resp.status_code == 200:
                    body = resp.json()
                    raw_matches = body.get("matches") or []
                    out: list[tuple[str, float, dict[str, Any], list[float]]] = []
                    for m in raw_matches:
                        if not isinstance(m, dict):
                            continue
                        tid = str(m.get("id") or "")
                        score = float(m.get("score") or 0.0)
                        out.append(
                            (
                                tid,
                                score,
                                dict(m.get("metadata") or {}),
                                list(m.get("values") or []),
                            )
                        )
                    self.last_error = None
                    return out
                if resp.status_code == 400:
                    self._use_documents_api = True
                else:
                    self.last_error = self._format_http_error(resp)
                    return []
            except Exception as exc:
                self.last_error = type(exc).__name__
                return []

        doc_path = self.documents_search_path(namespace)
        self.called_paths.append(f"POST {doc_path}")
        doc_url = self.gateway.build_url("pinecone", conn_id, doc_path)
        doc_payload: dict[str, Any] = {
            "top_k": top_k,
            "score_by": [
                {
                    "type": "dense_vector",
                    "fields": ["embedding"],
                    "values": list(vector),
                }
            ],
            "include_fields": ["*"],
        }
        if flt:
            doc_payload["filter"] = flt
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    doc_url,
                    json=doc_payload,
                    headers=self._documents_headers(),
                )
            self.last_status_code = resp.status_code
            if resp.status_code != 200:
                self.last_error = self._format_http_error(resp)
                return []
            body = resp.json()
            raw_matches = (
                body.get("matches")
                or (body.get("result") or {}).get("hits")
                or body.get("documents")
                or []
            )
            out_docs: list[tuple[str, float, dict[str, Any], list[float]]] = []
            for m in raw_matches:
                if not isinstance(m, dict):
                    continue
                tid = str(m.get("_id") or m.get("id") or "")
                raw_score = m.get("_score") if m.get("_score") is not None else m.get("score")
                score = float(raw_score if raw_score is not None else 0.0)
                meta, values = self._document_to_metadata_and_vector(m)
                out_docs.append((tid, score, meta, values))
            self.last_error = None
            return out_docs
        except Exception as exc:
            self.last_error = type(exc).__name__
            return []

    async def query_similar(
        self,
        namespace: str,
        scenario_id: str,
        vector: list[float],
        top_k: int = 5,
        allowed_statuses: set[LessonStatus] | None = None,
    ) -> list[tuple[TraumaRecord, float]]:
        statuses = allowed_statuses or {LessonStatus.ACTIVE, LessonStatus.VERIFIED_BAN}
        status_values = {s.value for s in statuses}

        if self.runtime_mode == "local":
            path = self.query_path()
            self.called_paths.append(f"POST {path}")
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

        flt: dict[str, Any] = {
            "lesson_status": {"$in": sorted(status_values)},
        }
        if scenario_id:
            flt["scenario_id"] = {"$eq": scenario_id}

        raw_matches = await self._query_raw_similar(
            namespace=namespace,
            vector=vector,
            top_k=top_k,
            flt=flt,
        )
        return [
            (self._metadata_to_record(tid, namespace, meta, values), score)
            for tid, score, meta, values in raw_matches
        ]

    async def update_status(
        self,
        namespace: str,
        trauma_id: str,
        lesson_status: LessonStatus,
        extra_meta: dict[str, Any] | None = None,
    ) -> bool:
        set_metadata: dict[str, Any] = {"lesson_status": lesson_status.value}
        if extra_meta:
            set_metadata.update(extra_meta)

        if self.runtime_mode == "local":
            path = self.update_path()
            self.called_paths.append(f"POST {path}")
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

        if not self._use_documents_api:
            legacy_path = self.update_path()
            self.called_paths.append(f"POST {legacy_path}")
            url = self.gateway.build_url("pinecone", conn_id, legacy_path)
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
                if resp.status_code == 400:
                    self._use_documents_api = True
                else:
                    self.last_error = self._format_http_error(resp)
                    return False
            except Exception as exc:
                self.last_error = type(exc).__name__
                return False

        clean_fields = self._sanitize_doc_fields(set_metadata)
        doc_update_path = self.documents_update_path(namespace)
        self.called_paths.append(f"POST {doc_update_path}")
        doc_update_url = self.gateway.build_url("pinecone", conn_id, doc_update_path)
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    doc_update_url,
                    json={"documents": [{"_id": trauma_id, **clean_fields}]},
                    headers=self._documents_headers(),
                )
            self.last_status_code = resp.status_code
            if resp.status_code in (200, 201, 202):
                self.last_error = None
                return True
            if resp.status_code not in (400, 404, 405):
                self.last_error = self._format_http_error(resp)
                return False
        except Exception as exc:
            self.last_error = type(exc).__name__
            return False

        # Fallback: fetch existing document, merge fields, and documents/upsert
        existing = await self._fetch_raw_by_ids(namespace, [trauma_id], retry_on_empty=False)
        if not existing:
            return False
        doc_id, existing_meta, existing_vec = existing[0]
        merged = self._sanitize_doc_fields({**existing_meta, **clean_fields})
        doc_payload: dict[str, Any] = {"_id": doc_id, **merged}
        if existing_vec:
            doc_payload["embedding"] = [float(x) for x in existing_vec]
        return await self._documents_upsert(
            conn_id=conn_id,
            namespace=namespace,
            documents=[doc_payload],
        )

    async def save_resume_pointer(self, pointer: ResumePointer) -> bool:
        now_iso = datetime.now(timezone.utc).isoformat()
        meta: dict[str, Any] = {
            "pointer_json": pointer.model_dump_json(),
            "run_id": pointer.run_id,
            "phase": pointer.phase.value,
            "updated_at": now_iso,
        }
        pointer_ids = [f"resume_pointer:{pointer.run_id}", "resume_pointer:latest"]

        if self.runtime_mode == "local":
            path = self.upsert_path()
            self.called_paths.append(f"POST {path}")
            db = self._load_local_db()
            ns_bucket = db.setdefault(CONTROL_NAMESPACE, {})
            for pid in pointer_ids:
                ns_bucket[pid] = {
                    "id": pid,
                    "values": list(CONTROL_VECTOR_64),
                    "metadata": dict(meta),
                }
            self._save_local_db(db)
            self.last_status_code = 200
            self.last_error = None
            return True

        conn_id = await self.gateway.get_connection_id("pinecone")
        if not conn_id:
            self.last_error = "PINECONE_CONN_MISSING"
            return False

        if not self._use_documents_api:
            legacy_path = self.upsert_path()
            self.called_paths.append(f"POST {legacy_path}")
            url = self.gateway.build_url("pinecone", conn_id, legacy_path)
            payload = {
                "namespace": CONTROL_NAMESPACE,
                "vectors": [
                    {
                        "id": pid,
                        "values": list(CONTROL_VECTOR_64),
                        "metadata": dict(meta),
                    }
                    for pid in pointer_ids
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
                if resp.status_code == 400:
                    self._use_documents_api = True
                else:
                    self.last_error = self._format_http_error(resp)
                    return False
            except Exception as exc:
                self.last_error = type(exc).__name__
                return False

        docs = [
            {
                "_id": pid,
                "embedding": list(CONTROL_VECTOR_64),
                **meta,
            }
            for pid in pointer_ids
        ]
        return await self._documents_upsert(
            conn_id=conn_id,
            namespace=CONTROL_NAMESPACE,
            documents=docs,
        )

    @staticmethod
    def _parse_pointer_from_meta(
        meta: dict[str, Any],
        run_id: str | None = None,
    ) -> ResumePointer | None:
        raw_json = meta.get("pointer_json")
        if not raw_json or not isinstance(raw_json, str):
            return None
        try:
            ptr = ResumePointer.model_validate_json(raw_json)
        except Exception:
            return None
        if run_id is not None and ptr.run_id != run_id:
            return None
        return ptr

    async def load_active_resume_pointer(self, run_id: str | None = None) -> ResumePointer | None:
        target_id = f"resume_pointer:{run_id}" if run_id else "resume_pointer:latest"

        if self.runtime_mode == "local":
            db = self._load_local_db()
            ns_bucket = db.get(CONTROL_NAMESPACE, {})
            item = ns_bucket.get(target_id)
            if isinstance(item, dict):
                ptr = self._parse_pointer_from_meta(item.get("metadata") or {}, run_id=run_id)
                if ptr is not None:
                    return ptr
            # Fallback scan in local bucket
            candidates: list[tuple[str, ResumePointer]] = []
            for pid, entry in ns_bucket.items():
                if not isinstance(entry, dict) or not pid.startswith("resume_pointer:"):
                    continue
                meta = entry.get("metadata") or {}
                ptr = self._parse_pointer_from_meta(meta, run_id=run_id)
                if ptr is not None:
                    candidates.append((str(meta.get("updated_at") or ptr.expires_at), ptr))
            if candidates:
                candidates.sort(key=lambda pair: pair[0], reverse=True)
                return candidates[0][1]
            return None

        # Strongly-consistent fetch first
        raw_docs = await self._fetch_raw_by_ids(
            CONTROL_NAMESPACE,
            [target_id],
            retry_on_empty=False,
        )
        for _tid, meta, _vec in raw_docs:
            ptr = self._parse_pointer_from_meta(meta, run_id=run_id)
            if ptr is not None:
                return ptr

        if self.last_error == "PINECONE_CONN_MISSING":
            return None

        # Fallback: search in __savescum_control__
        flt = {"run_id": {"$eq": run_id}} if run_id else None
        raw_matches = await self._query_raw_similar(
            namespace=CONTROL_NAMESPACE,
            vector=list(CONTROL_VECTOR_64),
            top_k=5,
            flt=flt,
        )
        parsed_candidates: list[tuple[str, ResumePointer]] = []
        for _tid, _score, meta, _vec in raw_matches:
            ptr = self._parse_pointer_from_meta(meta, run_id=run_id)
            if ptr is not None:
                parsed_candidates.append((str(meta.get("updated_at") or ptr.expires_at), ptr))
        if parsed_candidates:
            parsed_candidates.sort(key=lambda pair: pair[0], reverse=True)
            return parsed_candidates[0][1]
        return None
