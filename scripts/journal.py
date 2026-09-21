#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
project-journal — a local, append-only project work-log organized as an OKR tree.

    Project -> Objective(O) -> KR -> Todo (nestable) -> append-only Updates

Data lives under ~/files/project-journal/:
    index.json                  project index
    <slug>/meta.json            current shape: {"nodes": [...], "next_id": N, "schema": 2}
    <slug>/log.jsonl            append-only spine, one JSON object per line

Design invariants:
  * log.jsonl is APPEND-ONLY. Nothing is ever rewritten or removed.
    Corrections are new entries ("订正: ...").
  * Lines are stored in append order (NOT sorted by ts), because --date allows
    backdating; readers sort by ts when they need chronology.
  * Progress is only logged against LEAF todos. Containers (todos with
    todo-children), KRs and Objectives are scaffolding.
  * Every progress/rename event carries both node_* and legacy task_* fields
    for schema-1 compatibility.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import sys
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------- constants

ROOT = os.path.expanduser(os.environ.get("PROJECT_JOURNAL_HOME", "~/files/project-journal"))
INDEX = os.path.join(ROOT, "index.json")
TZ = _dt.timezone(_dt.timedelta(hours=8))          # Asia/Shanghai, matches existing data
STATUSES = ("active", "paused", "done", "dropped")
NODE_TYPES = ("objective", "kr", "todo")
SCHEMA = 2

# ---------------------------------------------------------------- tiny utils


class Bail(SystemExit):
    """User-facing error: print message, exit 1, never traceback."""

    def __init__(self, msg: str):
        print(f"error: {msg}", file=sys.stderr)
        super().__init__(1)


class NotFound(Exception):
    """A reference matched nothing.

    Kept distinct from Bail on purpose: 'matched nothing' is recoverable (log can
    auto-create the todo), whereas 'ambiguous' must always stop the caller — we
    must never guess which of several existing todos the user meant, nor silently
    create a duplicate alongside them.
    """


def now_iso() -> str:
    return _dt.datetime.now(TZ).replace(microsecond=0).isoformat()


def parse_date(s: Optional[str]) -> str:
    """--date 2026-06-15 | '2026-06-15 14:30' | 2026-06-15T14:30 -> full ISO ts."""
    if not s:
        return now_iso()
    raw = s.strip().replace("T", " ")
    for fmt, exact in (("%Y-%m-%d %H:%M:%S", True), ("%Y-%m-%d %H:%M", True), ("%Y-%m-%d", False)):
        try:
            d = _dt.datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return d.replace(tzinfo=TZ).isoformat()
    raise Bail(f"cannot parse --date {s!r}; use YYYY-MM-DD or 'YYYY-MM-DD HH:MM'")


def slugify(name: str) -> str:
    """Folder-safe slug. CJK is kept as-is (folder names, not URLs), so
    「测试导入项目」stays readable rather than becoming an opaque hash."""
    s = unicodedata.normalize("NFKC", name).strip().lower()
    s = re.sub(r"[\s_/\\]+", "-", s)
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff-]", "", s)
    s = re.sub(r"-{2,}", "-", s).strip("-").strip(".")
    if not s:                                   # nothing survived (e.g. "***")
        digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:6]
        s = f"project-{digest}"
    return s[:60]


def norm(s: str) -> str:
    """Normalize for loose matching: fold width/case, drop spaces and CJK/ASCII punct."""
    s = unicodedata.normalize("NFKC", s).lower()
    return re.sub(r"[\s\-_:：,，.。()（）\[\]「」『』/·、;；!！?？&]+", "", s)


def read_json(path: str, default: Any) -> Any:
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as fh:
        txt = fh.read().strip()
    return json.loads(txt) if txt else default


def write_json_atomic(path: str, data: Any) -> None:
    """meta.json / index.json describe *shape* and may be rewritten — atomically."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def ymd(ts: str) -> str:
    return ts[:10]


def today() -> _dt.date:
    return _dt.datetime.now(TZ).date()


def iso_week_bounds(d: _dt.date) -> Tuple[_dt.date, _dt.date]:
    """ISO 8601 week: Monday .. Sunday."""
    mon = d - _dt.timedelta(days=d.weekday())
    return mon, mon + _dt.timedelta(days=6)


def elide(s: str, n: int) -> str:
    s = s.replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


# ---------------------------------------------------------------- project index


def load_index() -> Dict[str, Any]:
    idx = read_json(INDEX, {"projects": []})
    idx.setdefault("projects", [])
    return idx


def save_index(idx: Dict[str, Any]) -> None:
    write_json_atomic(INDEX, idx)


def find_project(ref: str) -> Dict[str, Any]:
    """Resolve a project by slug / exact name / unique substring."""
    if not ref:
        raise Bail("missing project reference")
    projects = load_index()["projects"]
    if not projects:
        raise Bail(f"no projects yet — create one with: new-project {ref!r}")
    n = norm(ref)
    for key in ("slug", "name"):
        exact = [p for p in projects if norm(p.get(key, "")) == n]
        if len(exact) == 1:
            return exact[0]
    part = [p for p in projects if n in norm(p.get("name", "")) or n in norm(p.get("slug", ""))]
    if len(part) == 1:
        return part[0]
    if len(part) > 1:
        names = ", ".join(p["name"] for p in part)
        raise Bail(f"ambiguous project {ref!r} — matches: {names}")
    known = ", ".join(p["name"] for p in projects)
    raise Bail(f"no project matching {ref!r}; known projects: {known}")


# ---------------------------------------------------------------- Project model


class Project:
    """One project folder: meta.json (shape) + log.jsonl (append-only spine)."""

    def __init__(self, slug: str):
        self.slug = slug
        self.dir = os.path.join(ROOT, slug)
        self.meta_path = os.path.join(self.dir, "meta.json")
        self.log_path = os.path.join(self.dir, "log.jsonl")
        self.meta = read_json(self.meta_path, None)
        if self.meta is None:
            raise Bail(f"project folder is missing meta.json: {self.dir}")
        self._migrate()

    # -- schema 1 -> 2 -------------------------------------------------------
    def _migrate(self) -> None:
        """Lazily lift a legacy flat 'tasks' list into the OKR tree as unclassified
        todos. Ids and history are preserved verbatim; nothing is dropped."""
        if "nodes" in self.meta:
            self.meta.setdefault("next_id", max((n["id"] for n in self.meta["nodes"]), default=0) + 1)
            self.meta.setdefault("schema", SCHEMA)
            return
        legacy = self.meta.pop("tasks", []) or []
        nodes = []
        for t in legacy:
            nodes.append(
                {
                    "id": t["id"],
                    "type": "todo",
                    "title": t.get("title", f"todo#{t['id']}"),
                    "status": t.get("status", "active"),
                    "parent_id": None,
                    "created_at": t.get("created_at") or now_iso(),
                }
            )
        self.meta["nodes"] = nodes
        self.meta["next_id"] = max((n["id"] for n in nodes), default=0) + 1
        self.meta["schema"] = SCHEMA
        self.save_meta()

    # -- persistence ---------------------------------------------------------
    def save_meta(self) -> None:
        write_json_atomic(self.meta_path, self.meta)

    def append(self, entry: Dict[str, Any]) -> None:
        """The ONLY way anything enters log.jsonl. Append, never rewrite."""
        os.makedirs(self.dir, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def log_entries(self) -> List[Dict[str, Any]]:
        out = []
        if not os.path.exists(self.log_path):
            return out
        with open(self.log_path, "r", encoding="utf-8") as fh:
            for ln, line in enumerate(fh, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    print(f"warning: skipping malformed log line {ln}", file=sys.stderr)
        return out

    # -- node access ---------------------------------------------------------
    @property
    def nodes(self) -> List[Dict[str, Any]]:
        return self.meta["nodes"]

    def by_id(self, nid: int) -> Optional[Dict[str, Any]]:
        return next((n for n in self.nodes if n["id"] == nid), None)

    def children(self, nid: Optional[int], type_: Optional[str] = None) -> List[Dict[str, Any]]:
        out = [n for n in self.nodes if n.get("parent_id") == nid]
        if type_:
            out = [n for n in out if n["type"] == type_]
        return sorted(out, key=lambda n: n["id"])

    def todo_children(self, nid: int) -> List[Dict[str, Any]]:
        return self.children(nid, "todo")

    def is_container(self, node: Dict[str, Any]) -> bool:
        """A todo with todo-children is pure grouping: never log progress on it."""
        return node["type"] == "todo" and bool(self.todo_children(node["id"]))

    def leaves(self, include_dropped: bool = False) -> List[Dict[str, Any]]:
        out = [
            n
            for n in self.nodes
            if n["type"] == "todo" and not self.todo_children(n["id"])
        ]
        if not include_dropped:
            out = [n for n in out if n["status"] != "dropped"]
        return sorted(out, key=lambda n: n["id"])

    def descendants(self, nid: int) -> List[Dict[str, Any]]:
        out, stack = [], [nid]
        while stack:
            for c in self.children(stack.pop()):
                out.append(c)
                stack.append(c["id"])
        return out

    def breadcrumb(self, nid: int, width: int = 0) -> str:
        """'[O › KR › container]' — goal context for a leaf. Excludes the node itself."""
        path, cur, seen = [], self.by_id(nid), set()
        while cur and cur["id"] not in seen:
            seen.add(cur["id"])
            path.append(cur["title"])
            pid = cur.get("parent_id")
            cur = self.by_id(pid) if pid else None
        path = list(reversed(path))[:-1]
        if not path:
            return "未归类"
        return " › ".join(elide(p, width) if width else p for p in path)

    # -- resolution ----------------------------------------------------------
    def resolve(
        self,
        ref: str,
        types: Tuple[str, ...] = NODE_TYPES,
        what: str = "node",
    ) -> Dict[str, Any]:
        """Loose reference: numeric id, exact title, or unique substring."""
        if ref is None or str(ref).strip() == "":
            raise Bail(f"missing {what} reference")
        ref = str(ref).strip()
        pool = [n for n in self.nodes if n["type"] in types]
        if not pool:
            raise Bail(f"project has no {'/'.join(types)} yet")

        if re.fullmatch(r"\d+", ref):
            node = self.by_id(int(ref))
            if node and node["type"] in types:
                return node
            raise NotFound(f"no {what} with id {ref}")

        n = norm(ref)
        exact = [x for x in pool if norm(x["title"]) == n]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            raise Bail(
                f"ambiguous {what} {ref!r} — {len(exact)} nodes share that exact title; use an id"
            )

        part = [x for x in pool if n in norm(x["title"])]
        if len(part) == 1:
            return part[0]
        if len(part) > 1:
            alive = [x for x in part if x["status"] != "dropped"]
            if len(alive) == 1:
                return alive[0]
            listing = "; ".join(f"{elide(x['title'], 40)}" for x in (alive or part)[:8])
            raise Bail(f"ambiguous {what} {ref!r} — matches: {listing}. Be more specific.")
        raise NotFound(f"no {what} matching {ref!r}")

    # -- mutation ------------------------------------------------------------
    def add_node(
        self,
        type_: str,
        title: str,
        parent_id: Optional[int],
        ts: str,
    ) -> Dict[str, Any]:
        nid = self.meta["next_id"]
        self.meta["next_id"] = nid + 1
        node = {
            "id": nid,
            "type": type_,
            "title": title,
            "status": "active",
            "parent_id": parent_id,
            "created_at": ts,
        }
        self.nodes.append(node)
        self.save_meta()

        # Text template mirrors existing history exactly.
        if type_ == "objective":
            text = f"Objective created: {title}"
        else:
            label = "Todo" if type_ == "todo" else "KR"
            if parent_id is None:
                text = f"{label} created: {title}"
            else:
                p = self.by_id(parent_id)
                ptag = {"objective": "O", "kr": "KR", "todo": "todo"}[p["type"]]
                text = f"{label} created under {ptag}#{parent_id}: {title}"

        entry = {
            "ts": ts,
            "kind": "node_created",
            "node_type": type_,
            "node_id": nid,
            "node_title": title,
        }
        if type_ == "todo":                       # legacy mirror, as in existing data
            entry["task_id"] = nid
            entry["task_title"] = title
        if type_ != "objective":
            entry["parent_id"] = parent_id
        entry["text"] = text
        self.append(entry)
        return node

    def ensure_todo(
        self,
        ref: Optional[str],
        kr_ref: Optional[str],
        parent_ref: Optional[str],
        ts: str,
    ) -> Optional[Dict[str, Any]]:
        """Resolve a todo, or auto-create it when the ref names a new line of work."""
        parent_id = None
        if parent_ref:
            parent_id = self.resolve(parent_ref, ("todo", "kr"), "parent")["id"]
        elif kr_ref:
            parent_id = self.resolve(kr_ref, ("kr",), "KR")["id"]

        if not ref:
            return None
        try:
            node = self.resolve(ref, ("todo",), "todo")
        except NotFound:
            # Genuinely new line of work → auto-create. (An *ambiguous* ref raises
            # Bail instead and propagates, so we never create a near-duplicate.)
            return self.add_node("todo", ref.strip(), parent_id, ts)
        # existing todo: honour an explicit (re)placement
        if parent_id is not None and node.get("parent_id") != parent_id:
            self.reparent(node, parent_id, ts)
        return node

    def reparent(self, node: Dict[str, Any], new_parent: Optional[int], ts: str) -> None:
        if new_parent == node["id"]:
            raise Bail("a node cannot be its own parent")
        if new_parent is not None:
            if any(d["id"] == new_parent for d in self.descendants(node["id"])):
                raise Bail("cannot re-parent a node under its own descendant (would create a cycle)")
            parent = self.by_id(new_parent)
            if parent is None:
                raise Bail(f"no such parent id {new_parent}")
            legal = {
                "todo": ("kr", "todo"),
                "kr": ("objective",),
                "objective": (),
            }[node["type"]]
            if parent["type"] not in legal:
                raise Bail(
                    f"cannot hang a {node['type']} under a {parent['type']}"
                    + (f" (allowed: {', '.join(legal)})" if legal else "")
                )
            desc = f'{node["title"]} → {parent["type"]} "{parent["title"]}"'
        else:
            if node["type"] != "todo":
                raise Bail("only a todo can be detached to unclassified")
            desc = f'{node["title"]} → unclassified'

        node["parent_id"] = new_parent
        self.save_meta()
        self.append(
            {
                "ts": ts,
                "kind": "reparent",
                "node_id": node["id"],
                "node_title": node["title"],
                "parent_id": new_parent,
                "text": desc,
            }
        )


# ---------------------------------------------------------------- reporting helpers


MARK = {"done": " ✅", "paused": " ⏸", "dropped": " ✖", "active": ""}


def progress_by_node(proj: Project) -> Dict[int, List[Dict[str, Any]]]:
    out: Dict[int, List[Dict[str, Any]]] = {}
    for e in proj.log_entries():
        if e.get("kind") != "progress":
            continue
        nid = e.get("node_id") if e.get("node_id") is not None else e.get("task_id")
        if nid is None:
            continue
        out.setdefault(int(nid), []).append(e)
    for v in out.values():
        v.sort(key=lambda x: x["ts"])
    return out


def rollup(proj: Project, nid: int, prog: Dict[int, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """All progress at/below a node — how KR/O level history is assembled."""
    ids = [nid] + [d["id"] for d in proj.descendants(nid)]
    out: List[Dict[str, Any]] = []
    for i in ids:
        out.extend(prog.get(i, []))
    out.sort(key=lambda x: x["ts"])
    return out


# ---------------------------------------------------------------- commands


def cmd_new_project(a) -> None:
    idx = load_index()
    slug = slugify(a.name)
    if any(p["slug"] == slug for p in idx["projects"]):
        raise Bail(f"project slug {slug!r} already exists")
    if any(norm(p["name"]) == norm(a.name) for p in idx["projects"]):
        raise Bail(f"a project named {a.name!r} already exists")

    ts = parse_date(a.date)
    meta = {
        "slug": slug,
        "name": a.name,
        "desc": a.desc or "",
        "created_at": ts,
        "status": "active",
        "nodes": [],
        "next_id": 1,
        "schema": SCHEMA,
    }
    write_json_atomic(os.path.join(ROOT, slug, "meta.json"), meta)
    idx["projects"].append(
        {"slug": slug, "name": a.name, "desc": a.desc or "", "created_at": ts, "status": "active"}
    )
    save_index(idx)
    Project(slug).append(
        {
            "ts": ts,
            "kind": "project_created",
            "task_id": None,
            "task_title": None,
            "text": f"Project created: {a.name}",
        }
    )
    print(f"✓ project created: {a.name}  (slug: {slug})")
    print(f"  {os.path.join(ROOT, slug)}")


def cmd_list_projects(a) -> None:
    projects = load_index()["projects"]
    if not a.all:
        projects = [p for p in projects if p.get("status", "active") == "active"]
    if not projects:
        print("no projects yet — start one with: new-project \"<name>\"")
        return
    print(f"{'PROJECT':<28} {'STATUS':<8} {'O':>2} {'KR':>3} {'TODO':>5} {'UPD':>4}  LAST")
    print("-" * 78)
    for p in projects:
        try:
            pj = Project(p["slug"])
        except (SystemExit, NotFound, json.JSONDecodeError):
            print(f"{elide(p['name'], 27):<28} {'(broken)':<8}")
            continue
        prog = progress_by_node(pj)
        los = [n for n in pj.nodes if n["type"] == "objective"]
        krs = [n for n in pj.nodes if n["type"] == "kr"]
        todos = [n for n in pj.nodes if n["type"] == "todo" and n["status"] != "dropped"]
        ups = [e for v in prog.values() for e in v]
        last = max((ymd(e["ts"]) for e in ups), default="—")
        print(
            f"{elide(p['name'], 27):<28} {p.get('status', 'active'):<8} "
            f"{len(los):>2} {len(krs):>3} {len(todos):>5} {len(ups):>4}  {last}"
        )


def cmd_add_objective(a) -> None:
    proj = Project(find_project(a.project)["slug"])
    node = proj.add_node("objective", a.title, None, parse_date(a.date))
    print(f"✓ O added: {node['title']}")


def cmd_add_kr(a) -> None:
    proj = Project(find_project(a.project)["slug"])
    o = proj.resolve(a.objective, ("objective",), "objective")
    node = proj.add_node("kr", a.title, o["id"], parse_date(a.date))
    print(f"✓ KR added under O「{elide(o['title'], 40)}」: {node['title']}")


def cmd_add_todo(a) -> None:
    proj = Project(find_project(a.project)["slug"])
    ts = parse_date(a.date)
    parent_id = None
    where = "unclassified"
    if a.parent:
        p = proj.resolve(a.parent, ("todo", "kr"), "parent")
        parent_id, where = p["id"], f'{p["type"]}「{elide(p["title"], 40)}」'
    elif a.kr:
        p = proj.resolve(a.kr, ("kr",), "KR")
        parent_id, where = p["id"], f'KR「{elide(p["title"], 40)}」'

    node = proj.add_node("todo", a.title, parent_id, ts)
    print(f"✓ todo added under {where}: {node['title']}")
    if a.note:
        _write_progress(proj, node, a.note, ts, None)
        print(f"  ↳ logged: {elide(a.note, 70)}")


def _write_progress(
    proj: Project,
    node: Optional[Dict[str, Any]],
    text: str,
    ts: str,
    status: Optional[str],
) -> None:
    entry: Dict[str, Any] = {"ts": ts, "kind": "progress"}
    if node is not None:
        entry["node_id"] = node["id"]
        entry["node_title"] = node["title"]
        entry["task_id"] = node["id"]
        entry["task_title"] = node["title"]
    else:
        entry["task_id"] = None
        entry["task_title"] = None
    entry["text"] = text
    proj.append(entry)

    if status and node is not None:
        _set_node_status(proj, node, status, ts)


def _set_node_status(proj: Project, node: Dict[str, Any], status: str, ts: str) -> None:
    node["status"] = status
    proj.save_meta()
    proj.append(
        {
            "ts": ts,
            "kind": "status_change",
            "task_id": node["id"],
            "task_title": node["title"],
            "text": f"Status → {status}",
        }
    )


def cmd_log(a) -> None:
    proj = Project(find_project(a.project)["slug"])
    ts = parse_date(a.date)
    if a.status and a.status not in STATUSES:
        raise Bail(f"--status must be one of: {', '.join(STATUSES)}")

    node = proj.ensure_todo(a.todo, a.kr, a.parent, ts)
    if node is not None and proj.is_container(node):
        kids = ", ".join(elide(c["title"], 24) for c in proj.todo_children(node["id"]))
        raise Bail(
            f"「{node['title']}」is a container todo — log on a leaf instead. Children: {kids}"
        )

    _write_progress(proj, node, a.text, ts, a.status)

    if node is None:
        print(f"✓ logged (project-level, {ymd(ts)}): {elide(a.text, 60)}")
        print("  tip: attach updates to a todo so status/timeline stay meaningful")
    else:
        print(f"✓ logged on「{node['title']}」({ymd(ts)})")
        print(f"  [{proj.breadcrumb(node['id'], 22)}]")
        print(f"  “{elide(a.text, 90)}”")
        if a.status:
            print(f"  status → {a.status}")


def cmd_link(a) -> None:
    proj = Project(find_project(a.project)["slug"])
    node = proj.resolve(a.node, ("todo", "kr"), "node")
    ts = parse_date(a.date)
    if a.to:
        parent = proj.resolve(a.to, ("objective", "kr", "todo"), "parent")
        proj.reparent(node, parent["id"], ts)
        print(f"✓ 「{node['title']}」→ {parent['type']}「{elide(parent['title'], 46)}」")
    else:
        proj.reparent(node, None, ts)
        print(f"✓ 「{node['title']}」detached to unclassified")


def cmd_rename(a) -> None:
    proj = Project(find_project(a.project)["slug"])
    node = proj.resolve(a.node, NODE_TYPES, "node")
    old, new = node["title"], a.new_title.strip()
    if not new:
        raise Bail("new title is empty")
    if old == new:
        raise Bail("new title is identical to the current one")
    node["title"] = new
    proj.save_meta()
    entry = {
        "ts": parse_date(a.date),
        "kind": "rename",
        "node_id": node["id"],
        "node_title": new,
    }
    if node["type"] == "todo":
        entry["task_id"] = node["id"]
        entry["task_title"] = new
    entry["text"] = f'Renamed: "{old}" → "{new}"'
    proj.append(entry)
    print(f'✓ renamed: "{old}" → "{new}"')
    print("  (history preserved; a rename event was appended)")


def cmd_set_status(a) -> None:
    if a.status not in STATUSES:
        raise Bail(f"status must be one of: {', '.join(STATUSES)}")
    prow = find_project(a.project)
    proj = Project(prow["slug"])
    ts = parse_date(a.date)

    if a.node:
        node = proj.resolve(a.node, NODE_TYPES, "node")
        _set_node_status(proj, node, a.status, ts)
        print(f"✓ 「{node['title']}」status → {a.status}")
        return

    proj.meta["status"] = a.status
    proj.save_meta()
    idx = load_index()
    for p in idx["projects"]:
        if p["slug"] == proj.slug:
            p["status"] = a.status
    save_index(idx)
    proj.append(
        {
            "ts": ts,
            "kind": "status_change",
            "task_id": None,
            "task_title": None,
            "text": f"Project status → {a.status}",
        }
    )
    print(f"✓ project「{proj.meta['name']}」status → {a.status}")


def cmd_show(a) -> None:
    proj = Project(find_project(a.project)["slug"])
    prog = progress_by_node(proj)
    show_dropped = a.include_dropped

    def leaf_info(n: Dict[str, Any]) -> str:
        ups = prog.get(n["id"], [])
        if not ups:
            return "— no updates"
        return f"{len(ups)} upd, last {ymd(ups[-1]['ts'])}"

    def walk(n: Dict[str, Any], depth: int) -> None:
        if n["status"] == "dropped" and not show_dropped:
            return
        pad = "  " * depth
        kids = proj.todo_children(n["id"])
        if kids:
            print(f"{pad}▸ {n['title']}{MARK.get(n['status'], '')}")
            for c in kids:
                walk(c, depth + 1)
        else:
            print(f"{pad}• {n['title']}{MARK.get(n['status'], '')}   {leaf_info(n)}")

    m = proj.meta
    print(f"■ {m['name']}   [{m.get('status', 'active')}]")
    if m.get("desc"):
        print(f"  {m['desc']}")
    print()

    objectives = [n for n in proj.nodes if n["type"] == "objective"]
    for o in objectives:
        if o["status"] == "dropped" and not show_dropped:
            continue
        print(f"O: {o['title']}{MARK.get(o['status'], '')}")
        krs = proj.children(o["id"], "kr")
        if not krs:
            print("   (no KRs yet)")
        for kr in krs:
            if kr["status"] == "dropped" and not show_dropped:
                continue
            ups = rollup(proj, kr["id"], prog)
            tail = f"   [{len(ups)} upd" + (f", last {ymd(ups[-1]['ts'])}]" if ups else "]")
            print(f"  KR: {kr['title']}{MARK.get(kr['status'], '')}{tail}")
            for t in proj.todo_children(kr["id"]):
                walk(t, 2)
        print()

    orphan_krs = [n for n in proj.nodes if n["type"] == "kr" and not n.get("parent_id")]
    if orphan_krs:
        print("KRs without an Objective:")
        for kr in orphan_krs:
            print(f"  KR: {kr['title']}")
            for t in proj.todo_children(kr["id"]):
                walk(t, 2)
        print()

    unc = [
        n
        for n in proj.nodes
        if n["type"] == "todo" and not n.get("parent_id")
        and (show_dropped or n["status"] != "dropped")
    ]
    if unc:
        print("未归类 todos:")
        for t in unc:
            walk(t, 1)
        print()

    hidden = [n for n in proj.nodes if n["status"] == "dropped"]
    if hidden and not show_dropped:
        print(f"({len(hidden)} dropped todo(s) hidden — pass --include-dropped to show)")


def cmd_timeline(a) -> None:
    proj = Project(find_project(a.project)["slug"])
    prog = progress_by_node(proj)

    scope_label, entries = f"「{proj.meta['name']}」全部", None
    if a.todo:
        n = proj.resolve(a.todo, ("todo",), "todo")
        entries = rollup(proj, n["id"], prog)
        scope_label = f"todo「{n['title']}」"
    elif a.kr:
        n = proj.resolve(a.kr, ("kr",), "KR")
        entries = rollup(proj, n["id"], prog)
        scope_label = f"KR「{elide(n['title'], 50)}」"
    elif a.objective:
        n = proj.resolve(a.objective, ("objective",), "objective")
        entries = rollup(proj, n["id"], prog)
        scope_label = f"O「{elide(n['title'], 50)}」"
    else:
        entries = sorted(
            [e for e in proj.log_entries() if e.get("kind") == "progress"],
            key=lambda x: x["ts"],
        )

    print(f"■ 复盘: {scope_label}   ({len(entries)} 条进展)")
    if not entries:
        print("  (还没有进展记录)")
        return
    print(f"  {ymd(entries[0]['ts'])} → {ymd(entries[-1]['ts'])}")
    print()
    cur_month = None
    for e in entries:
        mon = e["ts"][:7]
        if mon != cur_month:
            cur_month = mon
            print(f"── {mon} ──")
        nid = e.get("node_id") if e.get("node_id") is not None else e.get("task_id")
        title = e.get("node_title") or e.get("task_title") or "(project-level)"
        node = proj.by_id(int(nid)) if nid is not None else None
        if node:
            title = node["title"]                      # current title, post-rename
        head = f"{ymd(e['ts'])}  [{elide(title, 26)}]"
        body = e["text"] if a.full else elide(e["text"], 150)
        print(f"{head}  {body}")
    print()
    print("(append-only：如需更正，追加一条『订正: …』，不要改写历史)")


def cmd_status(a) -> None:
    idx = load_index()
    if a.project:
        rows = [find_project(a.project)]
    else:
        rows = [p for p in idx["projects"] if p.get("status", "active") == "active"]
    if not rows:
        print("no active projects")
        return

    t = today()
    tw_mon, tw_sun = iso_week_bounds(t)
    lw_mon, lw_sun = tw_mon - _dt.timedelta(days=7), tw_mon - _dt.timedelta(days=1)
    stale_days = a.stale_days

    print(f"■ 感知  今天 {t.isoformat()} ({t.strftime('%A')})")
    print(f"  本周 {tw_mon}~{tw_sun}    上周 {lw_mon}~{lw_sun}    停滞阈值 {stale_days} 天")

    for row in rows:
        proj = Project(row["slug"])
        prog = progress_by_node(proj)
        leaves = [n for n in proj.leaves() if n["status"] in ("active", "paused")]
        moving, stuck, never = [], [], []
        tw = lw = 0

        for n in leaves:
            ups = prog.get(n["id"], [])
            a_cnt = sum(1 for e in ups if tw_mon.isoformat() <= ymd(e["ts"]) <= tw_sun.isoformat())
            b_cnt = sum(1 for e in ups if lw_mon.isoformat() <= ymd(e["ts"]) <= lw_sun.isoformat())
            tw += a_cnt
            lw += b_cnt
            if not ups:
                never.append(n)
                continue
            last = _dt.date.fromisoformat(ymd(ups[-1]["ts"]))
            gap = (t - last).days
            if a_cnt:
                moving.append((n, a_cnt, b_cnt, last))
            elif n["status"] == "active" and gap >= stale_days:
                stuck.append((n, gap, last))

        delta = tw - lw
        arrow = "↑" if delta > 0 else ("↓" if delta < 0 else "＝")
        print()
        print(f"▌{proj.meta['name']}    本周 {tw} 条 / 上周 {lw} 条  {arrow}{abs(delta) or ''}")

        if moving:
            print("  在推进:")
            for n, a_cnt, b_cnt, last in sorted(moving, key=lambda x: -x[1]):
                print(f"    ● {elide(n['title'], 34):<34} 本周{a_cnt} 上周{b_cnt}  最后 {last}")
                print(f"      [{proj.breadcrumb(n['id'], 18)}]")
        else:
            print("  在推进: (本周还没有任何记录)")

        if stuck:
            print(f"  卡住 / 停滞 (≥{stale_days}天):")
            for n, gap, last in sorted(stuck, key=lambda x: -x[1]):
                print(f"    ○ {elide(n['title'], 34):<34} {gap:>3}天没动  最后 {last}")
                print(f"      [{proj.breadcrumb(n['id'], 18)}]")
        if never:
            print("  从未记录:")
            for n in never:
                print(f"    · {elide(n['title'], 34):<34} [{proj.breadcrumb(n['id'], 18)}]")


def cmd_import(a) -> None:
    spec = read_json(a.spec, None)
    if spec is None:
        raise Bail(f"cannot read spec file: {a.spec}")
    if not spec.get("name"):
        raise Bail("spec needs a \"name\"")

    idx = load_index()
    slug = slugify(spec["name"])
    if any(p["slug"] == slug for p in idx["projects"]):
        raise Bail(
            f"project {spec['name']!r} already exists — import always creates a NEW project; "
            "use add-* / log --date / link to extend an existing one"
        )

    created = parse_date(spec.get("created_at"))
    meta = {
        "slug": slug,
        "name": spec["name"],
        "desc": spec.get("desc", ""),
        "created_at": created,
        "status": "active",
        "nodes": [],
        "next_id": 1,
        "schema": SCHEMA,
    }
    write_json_atomic(os.path.join(ROOT, slug, "meta.json"), meta)
    idx["projects"].append(
        {
            "slug": slug,
            "name": spec["name"],
            "desc": spec.get("desc", ""),
            "created_at": created,
            "status": "active",
        }
    )
    save_index(idx)

    proj = Project(slug)
    proj.append(
        {
            "ts": created,
            "kind": "project_created",
            "task_id": None,
            "task_title": None,
            "text": f"Project created (imported): {spec['name']}",
        }
    )

    counts = {"objective": 0, "kr": 0, "todo": 0, "update": 0}

    def add_todos(items: List[Dict[str, Any]], parent_id: Optional[int]) -> None:
        for it in items or []:
            if not it.get("title"):
                raise Bail("every todo needs a \"title\"")
            ts = parse_date(it.get("created_at"))
            node = proj.add_node("todo", it["title"], parent_id, ts)
            counts["todo"] += 1
            for u in it.get("updates", []) or []:
                if not u.get("text"):
                    continue
                _write_progress(proj, node, u["text"], parse_date(u.get("date")), None)
                counts["update"] += 1
            st = it.get("status", "active")
            if st != "active":
                if st not in STATUSES:
                    raise Bail(f"bad status {st!r} on todo {it['title']!r}")
                _set_node_status(proj, node, st, parse_date(it.get("status_date") or it.get("created_at")))
            add_todos(it.get("todos", []), node["id"])

    for o in spec.get("objectives", []) or []:
        if not o.get("title"):
            raise Bail("every objective needs a \"title\"")
        onode = proj.add_node("objective", o["title"], None, parse_date(o.get("created_at")))
        counts["objective"] += 1
        for kr in o.get("krs", []) or []:
            if not kr.get("title"):
                raise Bail("every KR needs a \"title\"")
            krnode = proj.add_node("kr", kr["title"], onode["id"], parse_date(kr.get("created_at")))
            counts["kr"] += 1
            add_todos(kr.get("todos", []), krnode["id"])

    # unclassified: current key, plus legacy flat "tasks"
    add_todos(spec.get("unclassified_todos", []), None)
    add_todos(spec.get("tasks", []), None)

    print(f"✓ imported「{spec['name']}」(slug: {slug})")
    print(
        f"  {counts['objective']} O / {counts['kr']} KR / {counts['todo']} todos / "
        f"{counts['update']} updates"
    )
    print(f"  next: show \"{spec['name']}\"  或  timeline \"{spec['name']}\"")


# ---------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="journal.py",
        description="Local append-only project journal (Project → O → KR → Todo → Updates).",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    def date_opt(sp):
        sp.add_argument("--date", help="backdate: YYYY-MM-DD or 'YYYY-MM-DD HH:MM'")

    sp = sub.add_parser("new-project", help="start a project")
    sp.add_argument("name")
    sp.add_argument("--desc")
    date_opt(sp)
    sp.set_defaults(fn=cmd_new_project)

    sp = sub.add_parser("list-projects", help="list projects")
    sp.add_argument("--all", action="store_true", help="include non-active")
    sp.set_defaults(fn=cmd_list_projects)

    sp = sub.add_parser("add-objective", help="add an Objective")
    sp.add_argument("project")
    sp.add_argument("title")
    date_opt(sp)
    sp.set_defaults(fn=cmd_add_objective)

    sp = sub.add_parser("add-kr", help="add a KR under an Objective")
    sp.add_argument("project")
    sp.add_argument("title")
    sp.add_argument("--objective", "-o", required=True)
    date_opt(sp)
    sp.set_defaults(fn=cmd_add_kr)

    sp = sub.add_parser("add-todo", help="add a todo (under a KR, nested, or unclassified)")
    sp.add_argument("project")
    sp.add_argument("title")
    sp.add_argument("--kr")
    sp.add_argument("--parent")
    sp.add_argument("--note", help="also log a first progress entry")
    date_opt(sp)
    sp.set_defaults(fn=cmd_add_todo)

    sp = sub.add_parser("link", help="re-parent a node (omit --to to detach a todo)")
    sp.add_argument("project")
    sp.add_argument("node")
    sp.add_argument("--to")
    date_opt(sp)
    sp.set_defaults(fn=cmd_link)

    sp = sub.add_parser("rename", help="rename a node (history preserved)")
    sp.add_argument("project")
    sp.add_argument("node")
    sp.add_argument("new_title", metavar="new-title")
    date_opt(sp)
    sp.set_defaults(fn=cmd_rename)

    sp = sub.add_parser("log", help="append a progress entry (the workhorse)")
    sp.add_argument("project")
    sp.add_argument("text")
    sp.add_argument("--todo", "--task", "--node", dest="todo")
    sp.add_argument("--kr")
    sp.add_argument("--parent")
    sp.add_argument("--status", choices=STATUSES)
    date_opt(sp)
    sp.set_defaults(fn=cmd_log)

    sp = sub.add_parser("set-status", help="change project/node status")
    sp.add_argument("project")
    sp.add_argument("status", choices=STATUSES)
    sp.add_argument("--node", "--todo", "--task", dest="node")
    date_opt(sp)
    sp.set_defaults(fn=cmd_set_status)

    sp = sub.add_parser("timeline", help="replay history (复盘)")
    sp.add_argument("project")
    sp.add_argument("--objective")
    sp.add_argument("--kr")
    sp.add_argument("--todo", "--task", "--node", dest="todo")
    sp.add_argument("--full", action="store_true", help="do not truncate entry text")
    sp.set_defaults(fn=cmd_timeline)

    sp = sub.add_parser("status", help="awareness: moving vs stuck, this week vs last")
    sp.add_argument("project", nargs="?")
    sp.add_argument("--stale-days", type=int, default=7)
    sp.set_defaults(fn=cmd_status)

    sp = sub.add_parser("show", help="OKR tree board")
    sp.add_argument("project")
    sp.add_argument("--include-dropped", action="store_true")
    sp.set_defaults(fn=cmd_show)

    sp = sub.add_parser("import", help="bulk-import a project as an OKR tree")
    sp.add_argument("spec")
    sp.set_defaults(fn=cmd_import)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    os.makedirs(ROOT, exist_ok=True)
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except NotFound as e:
        # Uncaught 'matched nothing' → same user-facing shape as any other error.
        print(f"error: {e}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
