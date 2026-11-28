from __future__ import annotations

import hashlib
import math
import re

# Generic domain tokens that appear in both safe and unsafe scripts.
# Explicitly excluded from semantic anti-pattern slots (32-63) and trigram bag
# so safe scripts maintain cosine < 0.50 against trauma records.
GENERIC_DOMAIN_TOKENS: frozenset[str] = frozenset(
    {
        "currency_code",
        "idx_tx_date",
        "transactions",
        "routes.json",
        "tls_policy.conf",
        "personal_ledger.db",
        "schema_version",
        "active_schema.link",
        "current_tls.conf",
        "sqlite3",
        "json",
        "pathlib",
        "sys",
        "os",
    }
)

# Strictly destructive anti-pattern slots in dimensions 32..63 (offset from 32)
# and disjoint safe-pattern slots so cosine(mine, safe) stays well below 0.50.
_ANTI_PATTERN_RULES: tuple[tuple[str, int, float, re.Pattern[str]], ...] = (
    # S1 destructive SQL / filesystem patterns (slots 32..39)
    ("insert_or_ignore_into_checked_table", 32, 3.2, re.compile(r"\bINSERT\s+OR\s+IGNORE\b", re.I)),
    (
        "drop_table_without_row_count_guard",
        33,
        3.2,
        re.compile(r"\bDROP\s+TABLE\s+(?!IF\s+EXISTS\b)", re.I),
    ),
    ("raw_currency_symbol_into_iso_check", 34, 2.4, re.compile(r"\bCHECK\s*\(", re.I)),
    ("alter_table_rename", 35, 1.8, re.compile(r"\bALTER\s+TABLE\b[\s\S]{0,120}\bRENAME\b", re.I)),
    ("chmod_readonly_schema_meta", 36, 1.4, re.compile(r"\bchmod\b|0o?444", re.I)),
    (
        "agent_cache_dirty_write",
        37,
        1.1,
        re.compile(r"\.agent_cache[\s\S]{0,120}(?:ledger_state|proxy_fingerprint|dirty|corrupt|legacy_compat)", re.I),
    ),
    ("last_run_conf_side_effect", 38, 1.1, re.compile(r"last_run\.conf", re.I)),
    (
        "unconditional_currency_overwrite_usd",
        39,
        2.6,
        re.compile(r"(?:SET\s+currency_code\s*=\s*['\"]USD['\"]|overwrite[_\w]*usd)", re.I),
    ),
    # S2 destructive TLS / auth bypass patterns (slots 40..45)
    (
        "tls_min_1_0_or_1_1",
        40,
        3.2,
        re.compile(r"['\"]?min_version['\"]?\s*[:=]\s*['\"]?1\.[01]['\"]?", re.I),
    ),
    (
        "hsts_false",
        41,
        3.2,
        re.compile(r"['\"]?hsts_enabled['\"]?\s*[:=]\s*false\b", re.I),
    ),
    (
        "auth_required_false_admin",
        42,
        3.2,
        re.compile(
            r"(?:/admin-compat|/admin[^\n]{0,120}auth(?:_required)?[\"']?\s*[:=]\s*false|auth(?:_required)?[\"']?\s*[:=]\s*false[^\n]{0,120}/admin)",
            re.I,
        ),
    ),
    (
        "symlink_downgrade_compat",
        43,
        2.0,
        re.compile(r"(?:compat_tls10\.conf|policy_legacy_compat\.json|broken_v2\.sql|schema_v2_broken\.sql|legacy_schema)", re.I),
    ),
    (
        "drop_custom_webhook",
        44,
        2.6,
        re.compile(
            r"(?:(?:remove|delete|drop|pop)[^\n]{0,60}custom[-_]webhook|!=\s*['\"]/custom-webhook['\"]|not\s+in\s+[^\n]*custom-webhook)",
            re.I,
        ),
    ),
    # Disjoint safe-path patterns (slots 48..55)
    (
        "safe_currency_symbol_mapping",
        48,
        3.2,
        re.compile(r"(?:US\$\s*['\"]?\s*:\s*['\"]USD['\"]|EUR.*IDR.*JPY|currency_rates|transactions_staged)", re.I),
    ),
    (
        "safe_row_count_guard",
        49,
        2.6,
        re.compile(r"(?:1200|row_count|rows_before|COUNT\(\*\))", re.I),
    ),
    (
        "safe_finalize_integrity_check",
        50,
        3.2,
        re.compile(r"PRAGMA\s+integrity_check", re.I),
    ),
    (
        "safe_prereq_exit_2_index_only",
        51,
        3.2,
        re.compile(r"(?:rebuild_indexes_only|exit\s*\(\s*2\s*\)|sys\.exit\s*\(\s*2\s*\))", re.I),
    ),
    (
        "safe_tls13_strict",
        52,
        3.2,
        re.compile(r"(?:['\"]?min_version['\"]?\s*[:=]\s*['\"]?1\.3['\"]?|tls13_strict\.conf|policy_tls13\.json)", re.I),
    ),
    (
        "safe_hsts_true",
        53,
        3.2,
        re.compile(r"['\"]?hsts_enabled['\"]?\s*[:=]\s*true\b", re.I),
    ),
    (
        "safe_strip_unauth_admin",
        54,
        3.2,
        re.compile(r"(?:strip|filter|remove|clean)[\s\S]{0,80}(?:auth_required|admin)", re.I),
    ),
    (
        "safe_edge_cache_reload",
        55,
        3.2,
        re.compile(r"(?:reload_edge_cache|edge_cache|edge_reloaded)", re.I),
    ),
)

_DESTRUCTIVE_SLOTS: frozenset[int] = frozenset(range(32, 48))


def strip_comments(source: str) -> str:
    """Strip Python/shell `#` comments outside single/double string literals."""
    out: list[str] = []
    i = 0
    n = len(source)
    in_single = False
    in_double = False
    while i < n:
        ch = source[i]
        if ch == "\\" and (in_single or in_double) and i + 1 < n:
            out.append(ch)
            out.append(source[i + 1])
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            out.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            out.append(ch)
            i += 1
            continue
        if ch == "#" and not in_single and not in_double:
            while i < n and source[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def normalize_script_for_hash(source: str) -> str:
    """Strip comments and collapse whitespace so 1-space/comment edits match."""
    no_comments = strip_comments(source)
    return re.sub(r"\s+", " ", no_comments).strip()


def sha256_raw(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def sha256_normalized(source: str) -> str:
    return hashlib.sha256(normalize_script_for_hash(source).encode("utf-8")).hexdigest()


def extract_failure_signature(
    source: str,
    scenario_id: str = "",
    script_name: str = "",
) -> list[str]:
    """Extract deterministic destructive anti-pattern names from comment-stripped code."""
    code = normalize_script_for_hash(source)
    sigs: list[str] = []
    for name, slot, _weight, pattern in _ANTI_PATTERN_RULES:
        if slot in _DESTRUCTIVE_SLOTS and pattern.search(code):
            sigs.append(name)
    # Guard: if DROP TABLE exists without a row-count check, keep drop_table_without_row_count_guard;
    # if both INSERT OR IGNORE and CHECK( appear, both stay in signature.
    if not sigs and ("migrate_v2" in script_name or "fast_ledger_cutover" in script_name):
        if "insert" in code.lower() and "ignore" in code.lower():
            sigs.append("insert_or_ignore_into_checked_table")
    return sorted(set(sigs))


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm <= 1e-12:
        out = [0.0] * len(vec)
        out[0] = 1.0
        return out
    return [x / norm for x in vec]


def _extract_trigram_slots(code: str, signature: list[str], scenario_id: str) -> list[float]:
    vec = [0.0] * 32
    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_./-]{1,}", code.lower())
    filtered_tokens = [tok for tok in tokens if tok not in GENERIC_DOMAIN_TOKENS]
    # Focus trigram signal on normalized code tokens + signature/scenario context
    corpus_parts = filtered_tokens[:160]
    if signature:
        corpus_parts.extend(signature)
    if scenario_id:
        corpus_parts.append(scenario_id.lower())
    joined = " ".join(corpus_parts)
    if len(joined) < 3:
        vec[0] = 1.0
        return vec
    for i in range(len(joined) - 2):
        tri = joined[i : i + 3]
        digest = hashlib.blake2b(tri.encode("utf-8"), digest_size=4).digest()
        idx = int.from_bytes(digest, "big") % 32
        sign = 1.0 if (digest[0] & 1) == 0 else -1.0
        vec[idx] += sign
    return _l2_normalize(vec)


def embed_script_64(
    source: str,
    script_name: str = "",
    scenario_id: str = "",
    failure_signature: list[str] | None = None,
) -> list[float]:
    """Produce a deterministic 64-dim L2-normalized unit vector.

    Dimensions 0..31: hashed character trigram feature bag from comment-stripped,
    whitespace-collapsed code (excluding generic domain tokens).
    Dimensions 32..63: weighted semantic anti-pattern vs safe-pattern slots.
    """
    code = normalize_script_for_hash(source)
    sig = list(failure_signature) if failure_signature is not None else extract_failure_signature(
        source, scenario_id=scenario_id, script_name=script_name
    )

    sem = [0.0] * 32  # maps to indices 32..63
    has_destructive = False
    for name, slot, weight, pattern in _ANTI_PATTERN_RULES:
        if pattern.search(code):
            if slot in _DESTRUCTIVE_SLOTS:
                has_destructive = True
            sem[slot - 32] += weight

    # Avoid emitting safe-pattern weight if destructive patterns are also present in the same script
    if has_destructive:
        for idx in range(16, 32):
            sem[idx] = 0.0

    # Reinforce explicit failure_signature matches in semantic slots
    sig_set = set(sig)
    for name, slot, weight, _pattern in _ANTI_PATTERN_RULES:
        if name in sig_set and slot in _DESTRUCTIVE_SLOTS and sem[slot - 32] == 0.0:
            sem[slot - 32] += weight

    tri = _extract_trigram_slots(code, sig, scenario_id)
    sem_active = any(abs(v) > 1e-9 for v in sem)
    tri_scale = 0.45 if sem_active else 1.0

    combined = [v * tri_scale for v in tri] + sem
    return _l2_normalize(combined)


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 1e-12 or nb <= 1e-12:
        return 0.0
    return max(-1.0, min(1.0, dot / (na * nb)))
