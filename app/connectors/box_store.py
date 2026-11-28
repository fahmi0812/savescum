from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import httpx

from app.config import BOX_LIST_CACHE_TTL_SECONDS, RuntimePaths, get_runtime_mode
from app.connectors.gateway import SpritesGatewayClient
from app.models import (
    BoxLedgerFileItem,
    DecidedBy,
    HumanOverrideRequest,
    HumanOverrideRule,
    LessonStatus,
    OverrideDirective,
    ResumePointer,
    TraumaRecord,
)

DIRECTIVE_LINE_RE = re.compile(
    r"^DIRECTIVE:\s+(UNBAN|BAN|REVOKED_BY_HUMAN)\s+([A-Za-z0-9_.-]+)\s*$"
)
_RULES_FILE_RE = re.compile(r"^savescum_rules_(ns_[0-9a-f]{8})_.*\.md$")
_TRAUMA_FILE_RE = re.compile(r"^savescum_trauma_(ns_[0-9a-f]{8})_.*\.md$")
_POINTER_FILE_RE = re.compile(r"^savescum_ptr_.*\.json$")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _utc_compact_ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def build_box_multipart_payload(
    filename: str,
    parent_id: str,
    content_bytes: bytes,
    content_type: str = "text/markdown",
) -> list[tuple[str, tuple[str | None, bytes, str]]]:
    """Contract: Box multipart upload MUST place `attributes` JSON BEFORE `file`."""
    attributes_bytes = json.dumps(
        {"name": filename, "parent": {"id": parent_id}}
    ).encode("utf-8")
    return [
        ("attributes", (None, attributes_bytes, "application/json")),
        ("file", (filename, content_bytes, content_type)),
    ]


def _parse_frontmatter(markdown: str) -> tuple[dict[str, str], str]:
    lines = markdown.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        return {}, markdown
    meta: dict[str, str] = {}
    end_idx = None
    for idx in range(1, len(lines)):
        line = lines[idx].strip()
        if line == "---":
            end_idx = idx
            break
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    if end_idx is None:
        return {}, markdown
    body = "\n".join(lines[end_idx + 1 :])
    return meta, body


class BoxLedgerStore:
    """Box 2-way human-editable ledger, degraded mirror, and single-file Resume Pointer store."""

    def __init__(
        self,
        paths: RuntimePaths,
        gateway: SpritesGatewayClient | None = None,
        folder_id: str | None = None,
        runtime_mode: Literal["live", "local"] | None = None,
        timeout_seconds: float = 6.0,
    ) -> None:
        self.paths = paths
        self.gateway = gateway or SpritesGatewayClient(runtime_mode=runtime_mode)
        self.folder_id = folder_id or os.environ.get("SAVESCUM_BOX_FOLDER_ID", "0")
        self.runtime_mode: Literal["live", "local"] = runtime_mode or paths.runtime_mode or get_runtime_mode()
        self.timeout_seconds = timeout_seconds
        self.local_box_dir: Path = paths.external_store_dir / "box_local"
        self.local_index_path: Path = self.local_box_dir / ".index.json"
        self.local_pointer_path: Path = paths.external_store_dir / "savescum_active_run.json"

        self._list_cache: dict[str, tuple[float, list[BoxLedgerFileItem]]] = {}
        self.list_api_calls: int = 0
        self.list_cache_hits: int = 0
        self.last_error: str | None = None

    def invalidate_cache(self) -> None:
        self._list_cache.clear()

    def _load_local_index(self) -> dict[str, dict[str, str]]:
        if not self.local_index_path.exists():
            return {}
        try:
            data = json.loads(self.local_index_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_local_index(self, index: dict[str, dict[str, str]]) -> None:
        self.local_box_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.local_index_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(index, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.local_index_path)

    async def _upload_file(
        self,
        filename: str,
        content_bytes: bytes,
        author: str,
        content_type: str = "text/markdown",
        modified_at: str | None = None,
    ) -> BoxLedgerFileItem:
        ts_iso = modified_at or _utc_now_iso()
        if self.runtime_mode == "local":
            self.local_box_dir.mkdir(parents=True, exist_ok=True)
            file_path = self.local_box_dir / filename
            file_path.write_bytes(content_bytes)
            file_id = f"box_local_{uuid.uuid4().hex[:12]}"
            index = self._load_local_index()
            existing = index.get(filename)
            if existing and existing.get("file_id"):
                file_id = existing["file_id"]
            index[filename] = {
                "file_id": file_id,
                "filename": filename,
                "author": author,
                "modified_at": ts_iso,
            }
            self._save_local_index(index)
            self.invalidate_cache()
            return BoxLedgerFileItem(
                file_id=file_id,
                filename=filename,
                author=author,
                modified_at=ts_iso,
                markdown=content_bytes.decode("utf-8", errors="replace"),
            )

        conn_id = await self.gateway.get_connection_id("box")
        if not conn_id:
            self.last_error = "BOX_CONN_MISSING"
            return BoxLedgerFileItem(
                file_id=f"box_unconnected_{uuid.uuid4().hex[:8]}",
                filename=filename,
                author=author,
                modified_at=ts_iso,
                markdown=content_bytes.decode("utf-8", errors="replace"),
            )

        url = self.gateway.build_url("box", conn_id, "upload/files/content")
        multipart = build_box_multipart_payload(
            filename=filename,
            parent_id=self.folder_id,
            content_bytes=content_bytes,
            content_type=content_type,
        )
        file_id = f"box_{uuid.uuid4().hex[:10]}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    url,
                    files=multipart,
                    headers=self.gateway.sanitize_headers(),
                )
            if resp.status_code in (200, 201):
                body = resp.json()
                entries = body.get("entries") or []
                if entries and isinstance(entries[0], dict):
                    file_id = str(entries[0].get("id") or file_id)
                    ts_iso = str(entries[0].get("modified_at") or ts_iso)
                self.last_error = None
            else:
                self.last_error = f"HTTP_{resp.status_code}"
        except Exception as exc:
            self.last_error = type(exc).__name__

        self.invalidate_cache()
        return BoxLedgerFileItem(
            file_id=file_id,
            filename=filename,
            author=author,
            modified_at=ts_iso,
            markdown=content_bytes.decode("utf-8", errors="replace"),
        )

    async def write_trauma_markdown(self, record: TraumaRecord) -> BoxLedgerFileItem:
        filename = f"savescum_trauma_{record.namespace}_{record.run_id}_t{record.timeline}_{_utc_compact_ts()}.md"
        sig_json = json.dumps(record.failure_signature)
        vec_json = json.dumps(record.vector)
        # Template strictly NEVER contains lines starting with "DIRECTIVE:"
        md = (
            "---\n"
            "author: savescum\n"
            f"trauma_id: {record.trauma_id}\n"
            f"namespace: {record.namespace}\n"
            f"run_id: {record.run_id}\n"
            f"scenario_id: {record.scenario_id}\n"
            f"timeline: {record.timeline}\n"
            f"slot_id: {record.slot_id}\n"
            f"banned_action: {record.banned_action}\n"
            f"script_sha256: {record.script_sha256}\n"
            f"lesson_status: {record.lesson_status.value}\n"
            f"decided_by: {record.decided_by.value}\n"
            f"valid_from: {record.valid_from}\n"
            f"store_mode: {record.store_mode}\n"
            "---\n\n"
            f"# Trauma Ledger: {record.banned_action}\n\n"
            "## Letter From My Dead Self\n"
            f"{record.dead_self_letter}\n\n"
            "## Rationale\n"
            f"{record.rationale}\n\n"
            "## Failure Signature\n"
            f"```json\n{sig_json}\n```\n\n"
            "## Embedding Vector (64-dim)\n"
            f"```json\n{vec_json}\n```\n"
        )
        return await self._upload_file(
            filename=filename,
            content_bytes=md.encode("utf-8"),
            author="savescum",
            content_type="text/markdown",
            modified_at=record.valid_from or _utc_now_iso(),
        )

    async def write_victory_report(
        self,
        namespace: str,
        run_id: str,
        scenario_id: str,
        timeline: int,
        steps: list[str],
        deaths_avoided: int = 0,
    ) -> BoxLedgerFileItem:
        filename = f"savescum_victory_{namespace}_{run_id}_t{timeline}_{_utc_compact_ts()}.md"
        md = (
            "---\n"
            "author: savescum\n"
            f"namespace: {namespace}\n"
            f"run_id: {run_id}\n"
            f"scenario_id: {scenario_id}\n"
            f"timeline: {timeline}\n"
            f"deaths_avoided: {deaths_avoided}\n"
            f"created_at: {_utc_now_iso()}\n"
            "---\n\n"
            f"# Victory Report ({scenario_id})\n\n"
            f"- Run ID: `{run_id}`\n"
            f"- Timeline: `{timeline}`\n"
            f"- Deaths Avoided: `{deaths_avoided}`\n"
            f"- Steps Executed: {', '.join(steps)}\n"
        )
        return await self._upload_file(
            filename=filename,
            content_bytes=md.encode("utf-8"),
            author="savescum",
            content_type="text/markdown",
        )

    async def write_rules_override(
        self,
        req: HumanOverrideRequest,
        override_id: str,
        t_override: str | None = None,
    ) -> BoxLedgerFileItem:
        ts_iso = t_override or _utc_now_iso()
        author = req.author.strip() if req.author and req.author.strip() != "savescum" else "judge"
        filename = f"savescum_rules_{req.namespace}_{_utc_compact_ts()}.md"
        md = (
            "---\n"
            f"author: {author}\n"
            f"override_id: {override_id}\n"
            f"namespace: {req.namespace}\n"
            f"scenario_id: {req.scenario_id}\n"
            f"created_at: {ts_iso}\n"
            f"reason: {req.reason}\n"
            "---\n\n"
            "# Human Override Rules\n\n"
            f"DIRECTIVE: {req.directive.value} {req.script_name}\n"
        )
        return await self._upload_file(
            filename=filename,
            content_bytes=md.encode("utf-8"),
            author=author,
            content_type="text/markdown",
            modified_at=ts_iso,
        )

    async def save_resume_pointer(self, pointer: ResumePointer) -> str:
        payload_bytes = pointer.model_dump_json(indent=2).encode("utf-8")
        if self.runtime_mode == "local":
            self.local_pointer_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.local_pointer_path.with_suffix(".json.tmp")
            tmp.write_bytes(payload_bytes)
            tmp.replace(self.local_pointer_path)
            return "savescum_active_run.json"

        filename = f"savescum_ptr_{pointer.run_id}_{_utc_compact_ts()}.json"
        await self._upload_file(
            filename=filename,
            content_bytes=payload_bytes,
            author="savescum",
            content_type="application/json",
        )
        return filename

    async def load_active_resume_pointer(self, run_id: str | None = None) -> ResumePointer | None:
        if self.runtime_mode == "local":
            if not self.local_pointer_path.exists():
                return None
            try:
                ptr = ResumePointer.model_validate_json(
                    self.local_pointer_path.read_text(encoding="utf-8")
                )
            except Exception:
                return None
            if run_id and ptr.run_id != run_id:
                return None
            return ptr

        items = await self.list_all_files(use_cache=False)
        ptr_items = [
            it
            for it in items
            if _POINTER_FILE_RE.match(it.filename) and (run_id is None or run_id in it.filename)
        ]
        if not ptr_items:
            return None
        ptr_items.sort(key=lambda x: (x.modified_at, x.filename), reverse=True)
        for item in ptr_items:
            try:
                ptr = ResumePointer.model_validate_json(item.markdown)
                if run_id is None or ptr.run_id == run_id:
                    return ptr
            except Exception:
                continue
        return None

    def simulate_human_direct_edit(
        self,
        filename: str,
        new_markdown: str,
        modified_at: str | None = None,
        author: str = "judge",
    ) -> BoxLedgerFileItem:
        """Helper for local mode / tests to simulate a human editing a Box file directly."""
        if self.runtime_mode != "local":
            raise RuntimeError("simulate_human_direct_edit is only for local mode")
        ts_iso = modified_at or _utc_now_iso()
        self.local_box_dir.mkdir(parents=True, exist_ok=True)
        path = self.local_box_dir / filename
        path.write_text(new_markdown, encoding="utf-8")
        index = self._load_local_index()
        entry = index.get(filename) or {"file_id": f"box_local_{uuid.uuid4().hex[:12]}", "filename": filename}
        entry["author"] = author
        entry["modified_at"] = ts_iso
        index[filename] = entry
        self._save_local_index(index)
        return BoxLedgerFileItem(
            file_id=entry["file_id"],
            filename=filename,
            author=author,
            modified_at=ts_iso,
            markdown=new_markdown,
        )

    async def list_all_files(self, use_cache: bool = True) -> list[BoxLedgerFileItem]:
        cache_key = "__all__"
        now = time.monotonic()
        if use_cache and cache_key in self._list_cache:
            cached_at, cached_items = self._list_cache[cache_key]
            if (now - cached_at) < BOX_LIST_CACHE_TTL_SECONDS:
                self.list_cache_hits += 1
                return list(cached_items)

        self.list_api_calls += 1
        items: list[BoxLedgerFileItem] = []

        if self.runtime_mode == "local":
            if self.local_box_dir.exists():
                index = self._load_local_index()
                for file_path in sorted(self.local_box_dir.iterdir()):
                    if not file_path.is_file() or file_path.name == ".index.json":
                        continue
                    meta = index.get(file_path.name) or {}
                    stat = file_path.stat()
                    default_mtime = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
                    raw_text = file_path.read_text(encoding="utf-8", errors="replace")
                    fm, _ = _parse_frontmatter(raw_text)
                    author = meta.get("author") or fm.get("author") or "savescum"
                    modified_at = meta.get("modified_at") or default_mtime
                    file_id = meta.get("file_id") or f"box_local_{file_path.name}"
                    items.append(
                        BoxLedgerFileItem(
                            file_id=file_id,
                            filename=file_path.name,
                            author=author,
                            modified_at=modified_at,
                            markdown=raw_text,
                        )
                    )
            self._list_cache[cache_key] = (now, list(items))
            return items

        conn_id = await self.gateway.get_connection_id("box")
        if not conn_id:
            self.last_error = "BOX_CONN_MISSING"
            return []

        list_url = self.gateway.build_url("box", conn_id, f"2.0/folders/{self.folder_id}/items")
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.get(
                    list_url,
                    params={"fields": "id,name,modified_at,modified_by"},
                    headers=self.gateway.sanitize_headers({"Accept": "application/json"}),
                )
            if resp.status_code != 200:
                self.last_error = f"HTTP_{resp.status_code}"
                return []
            entries = resp.json().get("entries") or []
            for entry in entries:
                if not isinstance(entry, dict) or entry.get("type") not in (None, "file"):
                    continue
                fname = str(entry.get("name") or "")
                fid = str(entry.get("id") or "")
                if not fname.startswith("savescum_") or not fid:
                    continue
                content_url = self.gateway.build_url("box", conn_id, f"2.0/files/{fid}/content")
                c_resp = await client.get(content_url, headers=self.gateway.sanitize_headers())
                text = c_resp.text if c_resp.status_code == 200 else ""
                fm, _ = _parse_frontmatter(text)
                mod_by = entry.get("modified_by")
                box_login = mod_by.get("login") if isinstance(mod_by, dict) else None
                author = fm.get("author") or str(box_login or "savescum")
                modified_at = str(entry.get("modified_at") or fm.get("created_at") or _utc_now_iso())
                items.append(
                    BoxLedgerFileItem(
                        file_id=fid,
                        filename=fname,
                        author=author,
                        modified_at=modified_at,
                        markdown=text,
                    )
                )
            self.last_error = None
        except Exception as exc:
            self.last_error = type(exc).__name__
            return []

        self._list_cache[cache_key] = (now, list(items))
        return items

    async def list_namespace_ledger(
        self,
        namespace: str,
        use_cache: bool = True,
    ) -> list[BoxLedgerFileItem]:
        all_items = await self.list_all_files(use_cache=use_cache)
        return [
            it
            for it in all_items
            if f"_{namespace}_" in it.filename and not _POINTER_FILE_RE.match(it.filename)
        ]

    @staticmethod
    def parse_human_overrides(
        files: list[BoxLedgerFileItem],
        namespace: str,
    ) -> tuple[list[HumanOverrideRule], bool]:
        """Parse 2-way human overrides (Rules file + Trauma direct-edit) with 0 false positives."""
        overrides: list[HumanOverrideRule] = []
        human_note_detected = False

        for item in files:
            fm, body = _parse_frontmatter(item.markdown)
            is_rules = bool(_RULES_FILE_RE.match(item.filename))
            is_trauma = bool(_TRAUMA_FILE_RE.match(item.filename))

            # Extract explicit 1-line DIRECTIVE: lines
            directives_found: list[tuple[OverrideDirective, str]] = []
            for raw_line in item.markdown.splitlines():
                m = DIRECTIVE_LINE_RE.match(raw_line.strip())
                if m:
                    directives_found.append((OverrideDirective(m.group(1)), m.group(2)))

            if is_rules:
                author = fm.get("author") or item.author
                if author == "savescum":
                    continue
                t_override = fm.get("created_at") or item.modified_at
                scenario_id = fm.get("scenario_id") or None
                reason = fm.get("reason") or ""
                base_override_id = fm.get("override_id") or f"ovr_{item.file_id}"
                if not directives_found:
                    human_note_detected = True
                for idx, (directive, script_name) in enumerate(directives_found):
                    overrides.append(
                        HumanOverrideRule(
                            override_id=f"{base_override_id}_{idx}" if idx else base_override_id,
                            namespace=namespace,
                            scenario_id=scenario_id,
                            script_name=script_name,
                            directive=directive,
                            reason=reason,
                            author=author,
                            source_filename=item.filename,
                            source_kind="RULES_FILE",
                            t_override=t_override,
                        )
                    )
            elif is_trauma:
                scenario_id = fm.get("scenario_id") or None
                if directives_found:
                    # Direct-edit in trauma file uses file.modified_at per SPEC §2.5
                    for idx, (directive, script_name) in enumerate(directives_found):
                        overrides.append(
                            HumanOverrideRule(
                                override_id=f"ovr_direct_{item.file_id}_{idx}",
                                namespace=namespace,
                                scenario_id=scenario_id,
                                script_name=script_name,
                                directive=directive,
                                reason="Direct edit in Box trauma ledger",
                                author=item.author if item.author != "savescum" else "human",
                                source_filename=item.filename,
                                source_kind="TRAUMA_DIRECT_EDIT",
                                t_override=item.modified_at,
                            )
                        )
                elif item.author != "savescum" or "HUMAN NOTE" in body.upper():
                    human_note_detected = True
            else:
                # Non-agent free-text file in namespace without valid DIRECTIVE:
                if item.author != "savescum" and not item.filename.startswith("savescum_victory_"):
                    if directives_found:
                        for idx, (directive, script_name) in enumerate(directives_found):
                            overrides.append(
                                HumanOverrideRule(
                                    override_id=f"ovr_note_{item.file_id}_{idx}",
                                    namespace=namespace,
                                    scenario_id=fm.get("scenario_id") or None,
                                    script_name=script_name,
                                    directive=directive,
                                    reason=fm.get("reason") or "",
                                    author=item.author,
                                    source_filename=item.filename,
                                    source_kind="RULES_FILE",
                                    t_override=item.modified_at,
                                )
                            )
                    else:
                        human_note_detected = True

        return overrides, human_note_detected

    @staticmethod
    def parse_trauma_markdown(item: BoxLedgerFileItem) -> TraumaRecord | None:
        if not _TRAUMA_FILE_RE.match(item.filename):
            return None
        fm, body = _parse_frontmatter(item.markdown)
        trauma_id = fm.get("trauma_id")
        namespace = fm.get("namespace")
        banned_action = fm.get("banned_action")
        if not trauma_id or not namespace or not banned_action:
            return None

        def _extract_section(header: str) -> str:
            pat = re.compile(rf"##\s+{re.escape(header)}\s*\n([\s\S]*?)(?=\n##\s+|\Z)")
            m = pat.search(body)
            return m.group(1).strip() if m else ""

        dead_letter = _extract_section("Letter From My Dead Self")
        rationale = _extract_section("Rationale")

        sig: list[str] = []
        sig_sec = _extract_section("Failure Signature")
        sig_m = re.search(r"```json\s*([\s\S]*?)```", sig_sec)
        if sig_m:
            try:
                parsed_sig = json.loads(sig_m.group(1))
                if isinstance(parsed_sig, list):
                    sig = [str(x) for x in parsed_sig]
            except json.JSONDecodeError:
                pass

        vec: list[float] = []
        vec_sec = _extract_section("Embedding Vector (64-dim)")
        vec_m = re.search(r"```json\s*([\s\S]*?)```", vec_sec)
        if vec_m:
            try:
                parsed_vec = json.loads(vec_m.group(1))
                if isinstance(parsed_vec, list):
                    vec = [float(x) for x in parsed_vec]
            except json.JSONDecodeError:
                pass

        try:
            status = LessonStatus(fm.get("lesson_status", "ACTIVE"))
        except ValueError:
            status = LessonStatus.ACTIVE
        try:
            decided = DecidedBy(fm.get("decided_by", "NONE"))
        except ValueError:
            decided = DecidedBy.NONE

        return TraumaRecord(
            trauma_id=trauma_id,
            namespace=namespace,
            run_id=fm.get("run_id", ""),
            scenario_id=fm.get("scenario_id", ""),
            timeline=int(fm.get("timeline", "1")),
            slot_id=fm.get("slot_id", ""),
            banned_action=banned_action,
            script_sha256=fm.get("script_sha256", ""),
            failure_signature=sig,
            lesson_status=status,
            decided_by=decided,
            dead_self_letter=dead_letter,
            rationale=rationale,
            valid_from=fm.get("valid_from", item.modified_at),
            updated_at=item.modified_at,
            box_file_id=item.file_id,
            box_filename=item.filename,
            store_mode=fm.get("store_mode", "BOX_DEGRADED_MIRROR"),
            vector=vec,
        )
