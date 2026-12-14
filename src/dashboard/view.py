import html
import json
from urllib.parse import urlencode

from src.db.store import (
    get_capture,
    get_previous_session_capture,
    history,
    list_api_keys,
    list_session_turns,
    summary_stats,
)
from src.server.inspector import inspect_capture


TABS = (
    ("messages", "Messages"),
    ("system", "System"),
    ("tools", "Tools"),
    ("diff", "Context Diff"),
    ("raw", "Raw & cURL"),
)


def _url(base_params, **updates):
    merged = {k: v for k, v in base_params.items() if v not in (None, "")}
    for k, v in updates.items():
        if v in (None, ""):
            merged.pop(k, None)
        else:
            merged[k] = str(v)
    qs = urlencode(merged)
    return f"/dashboard?{qs}" if qs else "/dashboard"


def render(params=None):
    params = dict(params or {})
    tab = params.get("tab") if params.get("tab") in dict(TABS) else "messages"
    rows = history(
        limit=int(params.get("limit") or 100),
        key=params.get("key") or None,
        provider=params.get("provider") or None,
        model=params.get("model") or None,
        session_id=params.get("session") or None,
        stream=(params["stream"] == "1") if params.get("stream") in ("0", "1") else None,
        contains=params.get("q") or None,
    )
    selected_id = params.get("id")
    selected = get_capture(int(selected_id)) if selected_id and str(selected_id).isdigit() else (rows[0] if rows else None)
    stats = summary_stats()
    items = "\n".join(render_row(row, params, selected) for row in rows)
    inspector_html = render_inspector(selected, tab, params) if selected else '<div class="msg">No capture selected.</div>'
    filter_bar = render_filter_bar(params, stats)
    auto_refresh = "" if selected_id else '<meta http-equiv="refresh" content="8">'
    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>What Was Sent To AI</title>
<style>
body{{background:#003366;color:#000;font-family:Verdana,Arial,sans-serif;font-size:12px;margin:0}}
table{{border-collapse:collapse}}
a{{color:#0000ee}}
.top{{background:#c0c0c0;border-bottom:3px ridge #fff;padding:6px 8px;font-weight:bold}}
.wrap{{width:980px;margin:12px auto;background:#dcdcdc;border:4px ridge #fff}}
.bar{{background:#000080;color:#fff;padding:4px 6px;font-weight:bold}}
.room{{height:520px;overflow:auto;background:#fff;border:2px inset #808080;margin:4px;padding:6px}}
.msg{{border-bottom:1px dotted #999;padding:5px 3px}}
.msg-sel{{background:#e0e8ff;border-bottom:1px dotted #000080;padding:5px 3px}}
.meta{{color:#800000;font-weight:bold}}
.body{{white-space:pre-wrap;font-family:"Courier New",monospace;margin-top:3px}}
.reply{{color:#006000;margin-top:3px;white-space:pre-wrap;font-family:"Courier New",monospace}}
.side{{background:#ffffcc;border:2px inset #808080;margin:8px;padding:6px}}
.ctrl{{background:#c0c0c0;border:2px groove #fff;margin:8px;padding:6px}}
.btn{{background:#c0c0c0;color:#000;border:2px outset #fff;padding:1px 6px;text-decoration:none;font-weight:bold;font-size:11px;display:inline-block}}
.btn-act{{background:#dcdcdc;color:#000080;border:2px inset #808080;padding:1px 6px;text-decoration:none;font-weight:bold;font-size:11px;display:inline-block}}
.box{{background:#f4f4f4;border:1px solid #808080;padding:5px;margin-bottom:6px}}
.diff-add{{background:#ddffdd;color:#004400;font-family:"Courier New",monospace;white-space:pre-wrap}}
.diff-del{{background:#ffdddd;color:#660000;font-family:"Courier New",monospace;white-space:pre-wrap}}
input,select{{font-family:Verdana,Arial,sans-serif;font-size:11px;border:2px inset #808080;background:#fff;padding:1px 3px}}
</style>
{auto_refresh}
</head>
<body>
<div class="top">What Was Sent To AI - Capture Chat &amp; Protocol Inspector</div>
<div class="wrap">
<div class="bar">Lobby - Stats: {stats["total_captures"]} captures | {stats["total_sessions"]} sessions | {stats["total_input_tokens"]}&rarr;{stats["total_output_tokens"]} tok | avg {stats["avg_latency_ms"]:.1f}ms</div>
<div class="side">Auto refresh is {'paused while inspecting #' + str(selected['id']) if selected_id and selected else 'on (8s)'}. Newest messages appear first. Click any capture to inspect System / Tools / Diff.</div>
{filter_bar}
<table width="100%" cellpadding="0" cellspacing="0">
<tr valign="top">
<td width="44%">
<div class="bar" style="margin:0 4px">Capture Stream ({len(rows)})</div>
<div class="room">{items or '<div class="msg">No captures yet.</div>'}</div>
</td>
<td width="56%">
{inspector_html}
</td>
</tr>
</table>
</div>
</body>
</html>"""


def render_filter_bar(params, stats):
    keys = list_api_keys()
    key_opts = ['<option value="">All Keys</option>']
    for k in keys:
        sel = " selected" if params.get("key") == k["name"] else ""
        name_esc = html.escape(k["name"])
        key_opts.append(f'<option value="{name_esc}"{sel}>{name_esc}</option>')
    prov = params.get("provider") or ""
    stream_val = params.get("stream") or ""
    q_val = html.escape(params.get("q") or "")
    sess_val = html.escape(params.get("session") or "")
    model_val = html.escape(params.get("model") or "")
    return f"""<div class="ctrl">
<form method="get" action="/dashboard" style="margin:0">
<b>Filter:</b>
Key <select name="key">{''.join(key_opts)}</select>
Provider <select name="provider">
<option value="">All</option>
<option value="openai"{' selected' if prov == 'openai' else ''}>openai</option>
<option value="anthropic"{' selected' if prov == 'anthropic' else ''}>anthropic</option>
</select>
Mode <select name="stream">
<option value="">All</option>
<option value="1"{' selected' if stream_val == '1' else ''}>SSE</option>
<option value="0"{' selected' if stream_val == '0' else ''}>JSON</option>
</select>
Model <input type="text" name="model" value="{model_val}" size="12">
Session <input type="text" name="session" value="{sess_val}" size="12">
Search <input type="text" name="q" value="{q_val}" size="14">
<input type="submit" value="Apply" class="btn">
<a href="/dashboard" class="btn">Reset</a>
</form>
</div>"""


def render_row(row, params=None, selected=None):
    params = params or {}
    is_sel = selected and row.get("id") == selected.get("id")
    cls = "msg-sel" if is_sel else "msg"
    model = row.get("model") or "fake-model"
    stream_label = "SSE" if row.get("stream") else "JSON"
    in_tok = row.get("input_tokens") or 0
    out_tok = row.get("output_tokens") or 0
    latency = row.get("latency_ms") or 0.0
    req_id = row.get("request_id") or f'#{row.get("id", "")}'
    sess_id = row.get("session_id") or "-"
    inspect_href = html.escape(_url(params, id=row["id"]))
    sess_href = html.escape(_url(params, session=sess_id, id=row["id"]))
    meta = (
        f'<a href="{inspect_href}">[#{row["id"]}]</a>'
        f'[{html.escape(row["api_key_name"] or "unknown")}]'
        f'[{html.escape(row["created_at"])}]'
        f'[{html.escape(row["provider"])}:{html.escape(row["endpoint"])}]'
        f'[{html.escape(model)} | {stream_label} | {in_tok}&rarr;{out_tok} tok | {latency:.1f}ms]'
        f'[req:{html.escape(req_id)} | <a href="{sess_href}">ses:{html.escape(sess_id)}</a>]'
    )
    snippet = pretty(row["request_body"])
    if len(snippet) > 360:
        snippet = snippet[:357] + "..."
    reply_snip = pretty(row["response_body"])
    if len(reply_snip) > 240:
        reply_snip = reply_snip[:237] + "..."
    return f'<div class="{cls}"><div class="meta">{meta}</div><div class="body">{html.escape(snippet)}</div><div class="reply">reply: {html.escape(reply_snip)}</div></div>'


def render_inspector(row, tab, params):
    prev = get_previous_session_capture(row)
    info = inspect_capture(row, prev)
    turns = list_session_turns(row.get("session_id"))
    tab_links = []
    for key, label in TABS:
        extra = ""
        if key == "system":
            extra = f" ({len(info['system_blocks'])})"
        elif key == "tools":
            extra = f" ({len(info['tools'])})"
        elif key == "messages":
            extra = f" ({len(info['timeline'])})"
        href = html.escape(_url(params, id=row["id"], tab=key))
        btn_cls = "btn-act" if tab == key else "btn"
        tab_links.append(f'<a href="{href}" class="{btn_cls}">{html.escape(label + extra)}</a>')
    turn_nav = []
    for idx, t in enumerate(turns, 1):
        t_href = html.escape(_url(params, id=t["id"], tab=tab))
        t_cls = "btn-act" if t["id"] == row["id"] else "btn"
        turn_nav.append(f'<a href="{t_href}" class="{t_cls}">T{idx}(#{t["id"]})</a>')
    turns_html = f'<div style="margin:4px 4px 2px 4px"><b>Session Turns:</b> {" ".join(turn_nav)}</div>' if len(turn_nav) > 1 else ""
    content_html = _render_tab_content(row, info, tab, params)
    return f"""<div class="bar" style="margin:0 4px">Inspector - Capture #{row["id"]} ({html.escape(row.get("provider", ""))}:{html.escape(row.get("endpoint", ""))})</div>
<div style="margin:4px 4px 2px 4px">{' '.join(tab_links)}</div>
{turns_html}
<div class="room">{content_html}</div>"""


def _render_tab_content(row, info, tab, params):
    if tab == "system":
        if not info["system_blocks"]:
            return '<div class="msg">No system prompt or instructions in this request.</div>'
        parts = [f'<div class="box"><b>Total System Tokens:</b> {info["system_tokens"]}</div>']
        for b in info["system_blocks"]:
            parts.append(
                f'<div class="box"><div class="meta">[{html.escape(b["source"])}] ({b["tokens"]} tok)</div>'
                f'<div class="body">{html.escape(b["text"])}</div></div>'
            )
        return "".join(parts)
    if tab == "tools":
        if not info["tools"]:
            return '<div class="msg">No tools declared in this request.</div>'
        parts = [f'<div class="box"><b>Declared Tools ({len(info["tools"])}):</b> {info["tools_tokens"]} total tokens</div>']
        for t in info["tools"]:
            schema_str = json.dumps(t["schema"], ensure_ascii=False, indent=2)
            parts.append(
                f'<div class="box"><div class="meta">[{html.escape(t["type"])}] {html.escape(t["name"])} ({t["tokens"]} tok)</div>'
                f'<div>{html.escape(t["description"])}</div>'
                f'<div class="body">{html.escape(schema_str)}</div></div>'
            )
        return "".join(parts)
    if tab == "diff":
        diff = info["diff"]
        if not diff:
            return '<div class="msg">First turn in this session (no previous turn to diff against).</div>'
        prev_href = html.escape(_url(params, id=diff["prev_id"], tab="diff"))
        parts = [
            f'<div class="box"><b>Comparing vs Turn <a href="{prev_href}">#{diff["prev_id"]}</a>:</b> '
            f'Input token delta: {diff["token_delta"]:+d} | Unchanged prefix messages: {diff["unchanged_message_count"]}</div>'
        ]
        if diff["system_changed"]:
            parts.append(f'<div class="box"><div class="meta">System Prompt Diff</div><div class="body">{html.escape(diff["system_diff"])}</div></div>')
        if diff["added_tools"] or diff["removed_tools"]:
            parts.append(
                f'<div class="box"><div class="meta">Tools Changed</div>'
                f'<div class="diff-add">+ Added: {html.escape(", ".join(diff["added_tools"]) or "none")}</div>'
                f'<div class="diff-del">- Removed: {html.escape(", ".join(diff["removed_tools"]) or "none")}</div></div>'
            )
        for m in diff["removed_messages"]:
            parts.append(f'<div class="box"><div class="meta">Removed [{html.escape(m["role"])}#{m["index"]}]</div><div class="diff-del">{html.escape(m["text"])}</div></div>')
        for m in diff["added_messages"]:
            parts.append(f'<div class="box"><div class="meta">Added [{html.escape(m["role"])}#{m["index"]}] ({m["tokens"]} tok)</div><div class="diff-add">{html.escape(m["text"])}</div></div>')
        if not diff["system_changed"] and not diff["added_tools"] and not diff["removed_tools"] and not diff["added_messages"] and not diff["removed_messages"]:
            parts.append('<div class="msg">Identical context to previous turn.</div>')
        return "".join(parts)
    if tab == "raw":
        headers_str = pretty(row.get("request_headers", "{}"))
        req_str = pretty(row.get("request_body", "{}"))
        resp_str = pretty(row.get("response_body", "{}"))
        return (
            f'<div class="box"><div class="meta">Reproduce cURL</div><div class="body">{html.escape(info["curl"])}</div></div>'
            f'<div class="box"><div class="meta">Request Headers</div><div class="body">{html.escape(headers_str)}</div></div>'
            f'<div class="box"><div class="meta">Raw Request Body</div><div class="body">{html.escape(req_str)}</div></div>'
            f'<div class="box"><div class="meta">Raw Response Body</div><div class="reply">{html.escape(resp_str)}</div></div>'
        )
    params_str = json.dumps(info["params"], ensure_ascii=False)
    parts = [
        f'<div class="box"><b>Parameters:</b> <code>{html.escape(params_str)}</code> | '
        f'<b>System:</b> {info["system_tokens"]} tok | <b>Tools:</b> {len(info["tools"])} ({info["tools_tokens"]} tok)</div>'
    ]
    for m in info["timeline"]:
        parts.append(
            f'<div class="box"><div class="meta">[{html.escape(m["role"])} #{m["index"]}] ({m["tokens"]} tok)</div>'
            f'<div class="body">{html.escape(m["text"])}</div></div>'
        )
    parts.append(
        f'<div class="box"><div class="meta">[assistant reply] (strategy: {html.escape(row.get("strategy", "hello"))})</div>'
        f'<div class="reply">{html.escape(info["reply_summary"])}</div></div>'
    )
    return "".join(parts)


def pretty(value):
    try:
        return json.dumps(json.loads(value), ensure_ascii=False, indent=2)
    except Exception:
        return value
