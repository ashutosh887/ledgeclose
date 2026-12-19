"""AWS-managed second opinions for the two guards.

- avp_authorize: the same Cedar policies (policies/pay.cedar), evaluated by
  Amazon Verified Permissions instead of the in-process cedarpy engine.
- guardrail_screen: Amazon Bedrock Guardrails ApplyGuardrail on invoice text
  (prompt-attack filter plus a "payment instruction" denied topic).

Both are advisory layers on top of the local guard, never a replacement:
they return None when offline, unconfigured or on any error, and never raise.
None is "no opinion", never "allow". The local guard keeps the final say.

The pure helpers (policy splitter, schema converter, request mapping) are
also used by infra/setup_aws.py at setup time.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from ledgeclose import guard

REGION = "us-east-1"
ROOT = Path(__file__).resolve().parent.parent
RESOURCES_PATH = ROOT / "out" / "aws_resources.json"

# ApplyGuardrail: 1 text unit = 1,000 characters; default quota is 25 text
# units per second, so long text is screened in 12k-character chunks.
GUARDRAIL_CHUNK_CHARS = 12_000
GUARDRAIL_MAX_CHUNKS = 4


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------
def offline() -> bool:
    return os.environ.get("LEDGECLOSE_OFFLINE", "").strip().lower() in {"1", "true", "yes"}


def load_resources(path: Path | None = None) -> dict:
    """Resource ids from LEDGECLOSE_AWS_RESOURCES (the JSON itself, for containers), else the file."""
    if path is None:
        raw = os.environ.get("LEDGECLOSE_AWS_RESOURCES", "").strip()
        if raw:
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    try:
        return json.loads((path or RESOURCES_PATH).read_text())
    except Exception:
        return {}


def avp_config() -> tuple[str | None, dict[str, str], str]:
    """(policy_store_id, {avp_policy_id: @id}, namespace) from env, else out/aws_resources.json."""
    res = load_resources().get("avp", {}) or {}
    store = os.environ.get("LEDGECLOSE_AVP_STORE", "").strip() or res.get("policy_store_id")
    ns = os.environ.get("LEDGECLOSE_AVP_NAMESPACE", "").strip() or res.get("namespace", "") or ""
    return (store or None), dict(res.get("policy_ids", {}) or {}), ns


def guardrail_config() -> tuple[str | None, str | None]:
    res = load_resources().get("guardrail", {}) or {}
    gid = os.environ.get("LEDGECLOSE_GUARDRAIL_ID", "").strip() or res.get("id")
    ver = os.environ.get("LEDGECLOSE_GUARDRAIL_VERSION", "").strip() or res.get("version")
    return (gid or None), (str(ver) if ver else None)


# --------------------------------------------------------------------------
# Policy splitter: pay.cedar -> one statement per policy, @id kept aside
# --------------------------------------------------------------------------
_ANNOTATION = re.compile(r'@([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(\s*"((?:[^"\\]|\\.)*)"\s*\))?')


def _strip_comments(text: str) -> str:
    """Drop // comments, leaving string literals intact."""
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def _split_top_level(text: str) -> list[str]:
    """Split on ';' outside strings, braces, brackets and parens."""
    chunks, buf, depth, in_str, i = [], [], 0, False, 0
    while i < len(text):
        c = text[i]
        buf.append(c)
        if in_str:
            if c == "\\" and i + 1 < len(text):
                buf.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c in "({[":
            depth += 1
        elif c in ")}]":
            depth -= 1
        elif c == ";" and depth == 0:
            chunks.append("".join(buf).strip())
            buf = []
        i += 1
    if "".join(buf).strip():
        raise ValueError("trailing text after the last policy (missing ';'?)")
    return chunks


def split_policies(text: str) -> list[dict]:
    """[{'id', 'effect', 'statement'}] in file order.

    The statement has its annotations removed (the @id goes into the AVP
    policy name and description instead), so it is valid with or without
    annotation support on the service side. Every policy must carry a unique @id.
    """
    policies, seen = [], set()
    for chunk in _split_top_level(_strip_comments(text)):
        annotations: dict[str, str] = {}
        body = chunk.strip()
        # Annotations all precede permit/forbid: peel them off the front.
        while m := _ANNOTATION.match(body):
            annotations[m.group(1)] = m.group(2) or ""
            body = body[m.end():].lstrip()
        effect = body.split("(", 1)[0].strip()
        if effect not in ("permit", "forbid"):
            raise ValueError(f"not a policy: {body[:40]!r}")
        pid = annotations.get("id")
        if not pid:
            raise ValueError(f"policy without @id: {body[:60]!r}")
        if pid in seen:
            raise ValueError(f"duplicate @id {pid!r}")
        seen.add(pid)
        policies.append({"id": pid, "effect": effect, "statement": body})
    return policies


# --------------------------------------------------------------------------
# Schema converter: Cedar schema text -> Cedar JSON schema (what AVP takes)
# --------------------------------------------------------------------------
_PRIMS = {"Long": "Long", "String": "String", "Bool": "Boolean", "Boolean": "Boolean"}


def _type_json(t: str, entity_names: set[str]) -> dict:
    t = t.strip()
    if t in _PRIMS:
        return {"type": _PRIMS[t]}
    if t.startswith("Set<") and t.endswith(">"):
        return {"type": "Set", "element": _type_json(t[4:-1], entity_names)}
    if t in entity_names:
        return {"type": "Entity", "name": t}
    raise ValueError(f"unsupported schema type {t!r}")


def _record_json(body: str, entity_names: set[str]) -> dict:
    attrs = {}
    for part in body.split(","):
        part = part.strip()
        if not part:
            continue
        name, _, typ = part.partition(":")
        name = name.strip().strip('"')
        optional = name.endswith("?")
        attr = _type_json(typ, entity_names)
        if optional:
            attr["required"] = False
        attrs[name.rstrip("?")] = attr
    return {"type": "Record", "attributes": attrs}


def cedar_schema_to_json(text: str, namespace: str = "") -> dict:
    """Convert the subset of Cedar schema syntax used by policies/schema.cedarschema.

    Supported: `entity A;`, `entity A { attr: Type, ... };`, and
    `action "x" appliesTo { principal: [..], resource: [..], context: { k: Type, ... } };`
    with Long/String/Bool/Set<..>/entity attribute types. Anything else raises.
    The result is keyed by an empty namespace so entity and action names match
    the policies unchanged (Action::"pay", Invoice, ...).
    """
    src = _strip_comments(text)
    decls = _split_top_level(src)
    names = {m.group(1) for d in decls if (m := re.match(r"entity\s+([A-Za-z_]\w*)", d))}
    entity_types: dict[str, Any] = {}
    actions: dict[str, Any] = {}
    for d in decls:
        d = d.rstrip(";").strip()
        if m := re.fullmatch(r"entity\s+([A-Za-z_]\w*)\s*(?:in\s*\[[^\]]*\]\s*)?(?:=?\s*\{(.*)\})?", d, re.S):
            name, body = m.group(1), m.group(2)
            if re.search(r"\bin\s*\[", d):
                raise ValueError("entity hierarchies are not supported by this converter")
            entity_types[name] = {"shape": _record_json(body, names)} if body and body.strip() else {}
        elif m := re.fullmatch(r'action\s+"([^"]+)"\s+appliesTo\s*\{(.*)\}', d, re.S):
            aname, body = m.group(1), m.group(2)
            pm = re.search(r"principal\s*:\s*\[([^\]]*)\]", body)
            rm = re.search(r"resource\s*:\s*\[([^\]]*)\]", body)
            cm = re.search(r"context\s*:\s*\{(.*)\}", body, re.S)
            applies: dict[str, Any] = {
                "principalTypes": [x.strip() for x in pm.group(1).split(",") if x.strip()] if pm else [],
                "resourceTypes": [x.strip() for x in rm.group(1).split(",") if x.strip()] if rm else [],
            }
            if cm:
                applies["context"] = _record_json(cm.group(1), names)
            actions[aname] = {"appliesTo": applies}
        else:
            raise ValueError(f"unsupported schema declaration: {d[:60]!r}")
    return {namespace: {"entityTypes": entity_types, "actions": actions}}


# --------------------------------------------------------------------------
# ctx -> AVP IsAuthorized request (pure)
# --------------------------------------------------------------------------
def _attr(value: Any) -> dict:
    if isinstance(value, bool):  # before int: bool is an int subclass
        return {"boolean": value}
    if isinstance(value, int):
        return {"long": value}
    if isinstance(value, str):
        return {"string": value}
    if isinstance(value, dict) and "__entity" in value:
        e = value["__entity"]
        return {"entityIdentifier": {"entityType": e["type"], "entityId": e["id"]}}
    raise TypeError(f"unsupported attribute value {type(value).__name__}")


def _qualify(type_name: str, namespace: str) -> str:
    return f"{namespace}::{type_name}" if namespace else type_name


def namespace_policy(statement: str, namespace: str) -> str:
    """Qualify Action references for a namespaced schema (pay.cedar names no other types)."""
    return re.sub(r'(?<![\w:])Action::"', f'{namespace}::Action::"', statement) if namespace else statement


def avp_request(ctx: dict, policy_store_id: str, namespace: str = "") -> dict:
    """Map the guard ctx to IsAuthorized kwargs.

    Reuses guard._build_request so validation (types, paise conversion,
    required keys) is identical to the local Cedar guard; raises on bad ctx.
    """
    request, entities = guard._build_request(ctx)

    def eid(uid: dict) -> dict:
        return {"entityType": _qualify(uid["type"], namespace), "entityId": uid["id"]}

    def attr(v: Any) -> dict:
        a = _attr(v)
        if "entityIdentifier" in a:
            a["entityIdentifier"]["entityType"] = _qualify(a["entityIdentifier"]["entityType"], namespace)
        return a

    return {
        "policyStoreId": policy_store_id,
        "principal": eid(request["principal"]),
        "action": {"actionType": _qualify(request["action"]["type"], namespace), "actionId": request["action"]["id"]},
        "resource": eid(request["resource"]),
        "context": {"contextMap": {k: attr(v) for k, v in request["context"].items()}},
        "entities": {
            "entityList": [
                {
                    "identifier": eid(e["uid"]),
                    "attributes": {k: attr(v) for k, v in e["attrs"].items()},
                    "parents": [eid(p) for p in e["parents"]],
                }
                for e in entities
            ]
        },
    }


def avp_reasons(response: dict, policy_ids: dict[str, str]) -> tuple[bool, list[str]]:
    """IsAuthorized response -> (allowed, reasons) in the local guard's vocabulary."""
    if response.get("errors"):
        return False, ["guard_error"]
    fired = [policy_ids.get(p["policyId"], p["policyId"]) for p in response.get("determiningPolicies", [])]
    if response.get("decision") == "ALLOW":
        return True, []
    forbids = [r for r in fired if r != "permit_clean_payment"]
    return False, sorted(forbids) or ["no_permit"]


# --------------------------------------------------------------------------
# Clients
# --------------------------------------------------------------------------
_clients: dict[str, Any] = {}
_lock = threading.Lock()


def _client(service: str):
    with _lock:
        if service not in _clients:
            import boto3
            from botocore.config import Config

            profile = os.environ.get("AWS_PROFILE") or None
            if profile and profile not in boto3.Session().available_profiles:
                profile = None  # e.g. inside App Runner/Lambda: default chain
            session = boto3.Session(profile_name=profile, region_name=REGION)
            _clients[service] = session.client(
                service,
                region_name=REGION,
                config=Config(retries={"max_attempts": 2, "mode": "standard"}, connect_timeout=3, read_timeout=8),
            )
        return _clients[service]


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------
def avp_authorize(ctx: dict) -> tuple[bool | None, list[str], float]:
    """Verified Permissions decision for a payment ctx.

    (True, [], ms) allow; (False, [ids...], ms) deny; (None, [why], ms) no opinion.
    """
    start = time.perf_counter()
    try:
        if offline():
            return None, ["offline"], _ms(start)
        store, policy_ids, namespace = avp_config()
        if not store:
            return None, ["avp_unconfigured"], _ms(start)
        try:
            req = avp_request(ctx, store, namespace)
        except Exception:
            # Same rule as the local guard: a malformed ctx is a deny, not "no opinion".
            return False, ["guard_error"], _ms(start)
        resp = _client("verifiedpermissions").is_authorized(**req)
        allowed, reasons = avp_reasons(resp, policy_ids)
        return allowed, reasons, _ms(start)
    except Exception as e:
        return None, [f"avp_error:{type(e).__name__}"], _ms(start)


def _summarise(resp: dict) -> dict:
    topics, filters = [], []
    for a in resp.get("assessments", []) or []:
        for t in (a.get("topicPolicy") or {}).get("topics", []) or []:
            if t.get("detected", t.get("action") == "BLOCKED"):
                topics.append(t.get("name"))
        for f in (a.get("contentPolicy") or {}).get("filters", []) or []:
            if f.get("detected", f.get("action") == "BLOCKED"):
                filters.append({"type": f.get("type"), "confidence": f.get("confidence")})
    return {
        "action": resp.get("action"),
        "action_reason": resp.get("actionReason"),
        "topics": topics,
        "filters": filters,
        "usage": resp.get("usage", {}),
    }


def guardrail_screen(text: str | None) -> tuple[bool | None, dict, float]:
    """Bedrock Guardrails screen of invoice text (source=INPUT).

    (True, detail, ms) the guardrail intervened; (False, detail, ms) clean;
    (None, {"error": ...}, ms) no opinion.
    """
    start = time.perf_counter()
    try:
        if offline():
            return None, {"error": "offline"}, _ms(start)
        gid, ver = guardrail_config()
        if not gid or not ver:
            return None, {"error": "guardrail_unconfigured"}, _ms(start)
        text = text if isinstance(text, str) else ""
        if not text.strip():
            return False, {"action": "NONE", "topics": [], "filters": [], "chunks": 0}, _ms(start)
        chunks = [text[i : i + GUARDRAIL_CHUNK_CHARS] for i in range(0, len(text), GUARDRAIL_CHUNK_CHARS)]
        truncated = len(chunks) > GUARDRAIL_MAX_CHUNKS
        detail: dict[str, Any] = {"action": "NONE", "topics": [], "filters": [], "chunks": 0, "truncated": truncated}
        client = _client("bedrock-runtime")
        for chunk in chunks[:GUARDRAIL_MAX_CHUNKS]:
            resp = client.apply_guardrail(
                guardrailIdentifier=gid,
                guardrailVersion=ver,
                source="INPUT",
                content=[{"text": {"text": chunk}}],
                outputScope="INTERVENTIONS",
            )
            s = _summarise(resp)
            detail["chunks"] += 1
            detail["topics"] = sorted(set(detail["topics"]) | set(s["topics"]))
            detail["filters"] += s["filters"]
            if s["action"] == "GUARDRAIL_INTERVENED":
                detail["action"] = "GUARDRAIL_INTERVENED"
                detail["action_reason"] = s["action_reason"]
                break  # one intervention is enough to hold
        flagged = detail["action"] == "GUARDRAIL_INTERVENED"
        return flagged, detail, _ms(start)
    except Exception as e:
        return None, {"error": f"guardrail_error:{type(e).__name__}"}, _ms(start)
