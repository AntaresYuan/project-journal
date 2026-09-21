---
name: project-journal
description: "A local, append-only project work-log organized as an OKR tree: Project → Objective(O) → KR → Todo → append-only progress updates. Use WHENEVER the user wants to start/open a project, set its Objectives and KRs, break KRs into todos, record what they did today or this week, keep iterating on the same todo across sessions, review ('复盘') the full history, or sense ('感知') what is moving vs. stuck and what changed week-over-week. Trigger on '开一个项目', '定个O/KR', '把这个todo挂到某个KR下', '在X项目里记一条', '我今天做了Y', '更新一下进展', '复盘我做过的事', '这周相比上周做了什么', '哪些卡住了', 'log my progress', 'what have I been working on' — even without the word 'journal'. Progress is never overwritten; every update is appended so the full story stays recoverable. Data persists locally under ~/files/project-journal/. Not for throwaway todo lists, Feishu-backed tracking, or team task assignment."
---

# Project Journal

A lightweight system for the pattern: **open a project → set Objectives and KRs →
hang todos under the KRs → keep logging progress on those todos over weeks → later
replay and reflect.**

The whole point is **continuity and reflection**. A normal todo list throws work
away the moment it's "done." This does the opposite: every progress note is
*appended* to an immutable log, so months later the user can ask "what did I
actually do on this?" and get the full story back — in order, with dates.

Five layers:

| Layer | What it is | Example |
|---|---|---|
| **Project** | A long-running theme. Persists indefinitely. | 「ProductX 多线工作」 |
| **Objective (O)** | A big goal within the project. | 提升推荐核心指标 |
| **KR** | A measurable key result under an Objective. | 评估通过率提升到 40% |
| **Todo** | A work item under a KR. May nest into sub-todos. Has a status. | 推荐链路 › 精评 |
| **Update** | One append-only progress entry, timestamped. Never edited. | "跑了回测,通过率 +3%" |

Progress is **only** logged against **leaf** todos (the ones with no todo-children).
Objectives, KRs, and *container* todos are scaffolding that give the leaves meaning.
Todos can **nest arbitrarily deep**: a KR can hold grouping todos (e.g. 如何度量 /
如何优化), each of which holds sub-groups (画像 / 推荐链路 / 收集反馈), which finally
hold the concrete leaf items you log against. A todo can also sit **unclassified**
(no parent yet) — hang it under a KR or another todo later with `link`.

Data is stored locally under `~/files/project-journal/` and survives across
sessions. There is no cloud, no Feishu — deliberately, because the user asked for
local storage.

## The one tool you use

Everything goes through `scripts/journal.py`. Set `SKILL_DIR` to wherever this skill
lives, then:

```bash
python3 "$SKILL_DIR/scripts/journal.py" <command> ...
```

The script auto-creates `~/files/project-journal/` on first use, and lazily migrates
any older flat-task project into the OKR tree (existing todos land as *unclassified*,
ids and full history preserved). You never touch the JSON by hand — but if curious,
each project is a folder with `meta.json` (current shape: a `nodes` tree) and
`log.jsonl` (the append-only spine).

## Commands

| Command | Purpose |
|---|---|
| `new-project "<name>" [--desc "..."]` | Start a project |
| `list-projects [--all]` | List projects (active only unless `--all`) |
| `add-objective "<project>" "<title>" [--date ...]` | Add an Objective (O) |
| `add-kr "<project>" "<title>" --objective <O> [--date ...]` | Add a KR under an Objective |
| `add-todo "<project>" "<title>" [--kr <KR>] [--parent <node>] [--note "..."] [--date ...]` | Add a todo — under a KR (`--kr`) or nested under another todo (`--parent`); omit both for unclassified |
| `link "<project>" <node> [--to <parent>]` | **Re-parent**: todo→KR, todo→todo (nesting), or KR→O. Omit `--to` to detach a todo to unclassified. |
| `rename "<project>" <node> "<new title>"` | Rename a node. Shape-only; full history preserved, a rename event is logged. |
| `log "<project>" "<text>" [--todo <id-or-title>] [--kr <KR>] [--parent <node>] [--status <s>] [--date ...]` | **Record a progress entry (append-only).** The workhorse. |
| `set-status "<project>" <status> [--node <id-or-title>]` | Change project/node status |
| `timeline "<project>" [--objective <O>] [--kr <KR>] [--todo <t>]` | **Replay history (复盘)**, optionally scoped |
| `status ["<project>"] [--stale-days N]` | **Awareness (感知): moving vs. stuck, this week vs. last week** |
| `show "<project>"` | OKR tree board — current shape of one project |
| `import <spec.json>` | **Bulk-import a project as an OKR tree** |

`<status>` is one of: `active`, `paused`, `done`, `dropped`.

**References are loose.** Projects, objectives, KRs, todos can each be referenced by
exact name, slug, unique substring, or numeric id. `--todo` accepts an id (`--todo 1`)
or a title substring (`--todo 画像`). If a reference is ambiguous, the script says so;
pass something more specific. `--task`/`--node` still work as aliases for `--todo`.

**Backdating**: `add-*` and `log` take an optional `--date` (e.g. `--date 2026-06-15`
or `--date "2026-06-15 14:30"`) to place an entry in the past — essential when the
user tells you about something they did last week.

## How to map natural language to commands

The user talks casually. Route their words to the right command, inferring
project/O/KR/todo from context (including earlier in the conversation).

**"开一个项目做 X"** → `new-project "X"`. If they name Objectives/KRs/todos in the same
breath, add them too, top-down: `add-objective` → `add-kr --objective` → `add-todo --kr`.

**"定一个 O:提升留存" / "在这个项目下加个 KR"** → `add-objective`, then
`add-kr "<project>" "<kr title>" --objective "<O>"`.

**"在 X 项目里记一条:今天做了 Y" / "log that I did Y"** → `log "X" "Y" --todo "<todo>"`.
If Y belongs to an existing todo, attach it. If Y starts a brand-new line of work,
just pass `--todo "<new title>"` — it auto-creates the todo; add `--kr "<KR>"` to place
it under a KR right away, otherwise it lands unclassified. Prefer attaching updates to
a todo rather than leaving them project-level, so `status`/`timeline` stay meaningful.

**"继续更新那个画像的 todo"** → `log "<project>" "<what they did>" --todo 画像`. This is the
core continuity move: the *same* todo gets updated again and again. Never create a
duplicate todo for work that continues an existing one.

**"把这个 todo 挂到『评估通过率』这个 KR 下" / "这个 KR 归到某个 O 下" / "把 X 做成 Y
下面的子项"** → `link "<project>" <node> --to <parent>`. `--to` can be a KR (for a
todo), an Objective (for a KR), or **another todo** (to nest as a sub-item). To pull a
todo back out to unclassified, run `link "<project>" <todo>` with no `--to`.

**Deep structure.** When a KR needs internal organization (e.g. 如何度量 / 如何优化,
then 画像 / 推荐链路 / 收集反馈, then concrete items), build it with nested todos:
`add-todo ... --kr <KR>` for the top groups, then `add-todo ... --parent <group>` to go
deeper. **Container** todos (those with todo-children) are pure grouping — never log
progress on them; log on the leaves. `show`, `timeline --kr/--objective`, and `status`
all roll leaf history up through the tree automatically, and `status` skips containers.

**"这个 todo 改个名 / 标题写错了"** → `rename "<project>" <node> "<new title>"`. This
changes the node's title only; every past update stays intact (append-only), and a
rename event is recorded. Use it e.g. when a todo's title would collide with a new KR.

**"这个做完了" / "画像那块搞定了"** → `log ... --todo <t> --status done`, or
`set-status <project> done --node <t>`. Log a closing note when worth recording.

**"复盘一下 X" / "我在 X 上都做了什么"** → `timeline "X"`. Scope a single thread with
`--todo`, or a whole goal with `--objective`/`--kr`. Then summarize the replay in prose
— don't dump raw output; tell the story.

**"这周相比上周做了什么" / "哪些卡住了" / "给我个 status"** → `status` (all active
projects) or `status "X"`. Surfaces what moved this week, what's stuck (active but
untouched), week-over-week counts, and each todo's `[O › KR]` breadcrumb. Narrate the
highlights rather than pasting the table.

**"我有哪些项目" / "list my projects"** → `list-projects` to see the set. **But don't
stop at the summary table.** The user almost always wants to *see the shape*, not just
a count. So: if there is only **one** active project (or just a few), immediately follow
up with `show <that project>` for each and present the full **O → KR → todo** tree —
that expanded structure IS the answer. Only when there are many projects (say ≥4) do you
list them as a summary first and ask which to expand. Never reply with just the
project-count table and "which one do you want to see?" when there's a single project —
show its O/KR/todo breakdown directly.

## Importing an existing project (interview first, then bulk-load)

Often the work already happened before the journal existed — the user pastes a few
bullets. Don't dump them in verbatim. A good journal has **OKR structure and real
dates**, because that's what makes 复盘 and 感知 work later. Treat an import as a short
interview, then one clean `import` call.

**Step 1 — Parse.** From the bullets, draft a structure: project name, its Objectives
and KRs (infer them if the user thinks in goals), the todos under each KR, and which
progress notes belong to which todo. If the user has no clear O/KR in mind yet, it's
fine to import everything as unclassified todos and organize later with `link`.

**Step 2 — Find the gaps and ask** (one batched, friendly message, not one question at
a time):
  - **Dates**: "这些事大概是什么时候做的?给个月份或周就行" — even rough dates (「6月初」)
    beat none; map them to a plausible `YYYY-MM-DD`.
  - **O/KR grouping**: "我把这几个 todo 归到『提升留存』这个 O 下的『7日留存到30%』KR,对吗?"
  - **Todo status**: which are 已完成 / 还在推进 / 暂停 / 放弃了.
  - **Ordering within a todo**: if several notes share a todo but sequence is unclear.
Only ask about what genuinely matters. If the user already gave dates and structure,
skip to Step 3.

**Step 3 — Confirm the structure, then import.** Show the assembled O/KR/todo/date
structure compactly, get a nod, then build the JSON spec and run `import`. Spec shape:

```json
{
  "name": "ProductX 优化",
  "desc": "一句话背景",
  "created_at": "2026-06-01",
  "objectives": [
    {
      "title": "提升推荐核心指标",
      "krs": [
        {
          "title": "评估通过率提升到 40%",
          "todos": [
            {
              "title": "画像收紧回测",
              "status": "done",
              "created_at": "2026-06-01",
              "updates": [
                {"date": "2026-06-03", "text": "拉了 v1 基线数据"},
                {"date": "2026-06-10", "text": "回测通过率 +3%"}
              ]
            },
            {
              "title": "推荐链路",
              "todos": [
                {"title": "精评(自迭代)", "updates": [
                  {"date": "2026-07-02", "text": "prompt 调优,准确率 +3pct"}
                ]}
              ]
            }
          ]
        }
      ]
    }
  ],
  "unclassified_todos": [
    {"title": "杂项调研", "updates": [{"date": "2026-06-20", "text": "竞品调研"}]}
  ]
}
```

`objectives`, `unclassified_todos`, all dates, and `status` are optional (dates default
to now; status defaults to `active`). Any todo may itself carry a nested `todos` array
to build grouping levels. A legacy flat `"tasks": [...]` array is still accepted and
treated as unclassified todos. Write the spec to a temp file and run
`python3 "$SKILL_DIR/scripts/journal.py" import <spec.json>`. Import always creates a
*new* project — to add to an existing one, use `add-*` + `log --date` + `link` instead.

After importing, run `timeline` (or `show`) and give a short recap so the user can see
the history landed correctly and fix anything off.

## Working style

- **Confirm what you recorded.** After a `log`, tell the user which project/todo (and
  its KR) it landed on and echo the note, so they trust it went to the right place.
- **Don't invent structure the user didn't ask for.** If they just say "记一条", one
  `log` is enough. Reach for `add-objective`/`add-kr` only when the user thinks in goals.
- **Organize top-down, log bottom-up.** Build O → KR → todo when structuring; but every
  progress update lands on a *todo*, never on an O or KR directly.
- **Batch related calls.** If the user recounts a whole week in one message, issue
  several `log` calls in one turn.
- **For 复盘 and 感知, interpret — don't transcribe.** Turn the raw timeline/status into
  an honest narrative: what progressed, what stalled, what deserves attention next.
- **Never rewrite history.** If a past note was wrong, append a correction
  (`log ... "订正:实际是 ..."`). The log is append-only by design; that immutability is
  what makes long-term reflection trustworthy. `link` and `set-status` change *shape*,
  not the update history.

## Display conventions (how to present boards to the user)

Presentation only — the underlying data (all todos, real ids, full log, the O/KR tree)
is never altered. They exist because dropped todos and gappy id numbers are visual
noise the user doesn't want to see.

- **Hide dropped todos by default.** When you render a board / "所有任务" / 全量看板,
  omit any todo whose status is `dropped`. They stay in the data and can still be
  referenced; just not shown. Include them only when the user asks ("包括停用的" /
  "show dropped").
- **Do NOT show todo numbers/ids to the user.** Present todos (and Os/KRs) by title
  only. Real ids (which may be non-contiguous after drops) are for your own internal
  use when calling the script; never surface them, and never renumber them into a fake
  contiguous 1..N sequence.
- **Address nodes by title, not number**, both to the user and (via `--todo <substring>`)
  to the script. This keeps things stable when ids have gaps. Do show the `[O › KR]`
  breadcrumb — the goal context is signal, not noise.

## Example session

```
User: 开个项目「ProductX 优化」,定个 O「提升推荐核心指标」,下面一个 KR「评估通过率到40%」
  → new-project "ProductX 优化"
  → add-objective "ProductX 优化" "提升推荐核心指标"
  → add-kr "ProductX 优化" "评估通过率提升到 40%" --objective 提升推荐

User: 在那个 KR 下加个 todo「画像收紧回测」,今天拉了基线数据
  → add-todo "ProductX 优化" "画像收紧回测" --kr 评估通过率 --note "拉了 v1 画像基线数据"

User: 画像那个 todo 今天跑了回测,通过率+3%
  → log "ProductX 优化" "跑了收紧 must_have 的回测,通过率 +3%" --todo 画像

User: 新开一条线做意向分级校准,先不归类
  → log "ProductX 优化" "开始做意向分级校准,先看分布" --todo "意向分级校准"

User: 把意向分级那个 todo 也挂到评估通过率那个 KR 下
  → link "ProductX 优化" 意向分级 --to 评估通过率

User: 这周做了啥,有没有卡住的
  → status "ProductX 优化"     (then narrate: 哪些在推进、哪些几天没动被标记)

User: 复盘一下画像那条线
  → timeline "ProductX 优化" --todo 画像   (then tell the story start-to-finish)
```
