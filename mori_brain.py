#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Mori Brain - 记忆窗口
====================
单文件、仅 Python 3 标准库实现，无 Flask / FastAPI / 数据库依赖。
数据追加存储到：
  - timeline.json       (结构化记录，JSON 数组)
  - 01_TIMELINE_LOG.md  (人类可读的时间线，Markdown)

部署前必须改：
  - READ_TOKEN：只读暗号，读网页和 /raw 都要带 ?token=READ_TOKEN
  - TOKENS：每个 AI 一个独立口令，后端按口令自动署名

接口：
  GET  /            时间线网页（需 ?token=READ_TOKEN）
  GET  /raw         纯文本/Markdown 时间线（需 ?token=READ_TOKEN）
  POST /write       JSON 写入：{"token": ..., "tag": ..., "text": ...}
  GET  /quick_write?token=...&tag=...&text=...  快捷链接写入（手机点链接即可）
  GET  /healthz     存活检查

运行：
  python3 mori_brain.py
  环境变量 MORI_BRAIN_DIR / MORI_BRAIN_PORT 可覆盖默认路径与端口。
"""

import html
import json
import re
import uuid
import os
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# ---------------- 配置 ----------------
# 优先读取 config.json（或 MORI_CONFIG 指定的路径），其次环境变量。
# 代码里不保存任何真实口令。

CONFIG_PATH = os.environ.get("MORI_CONFIG", os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"))

def _load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}

_CFG = _load_config()

READ_TOKEN = os.environ.get("MORI_READ_SECRET") or _CFG.get("read_secret") or "YOUR_READ_TOKEN_HERE"
ADMIN_TOKEN = os.environ.get("MORI_ADMIN_SECRET") or _CFG.get("admin_secret") or ""
TOKENS = dict(_CFG.get("tokens") or {})
if os.environ.get("MORI_TOKENS_JSON"):
    try:
        TOKENS.update(json.loads(os.environ["MORI_TOKENS_JSON"]))
    except ValueError:
        pass

# ---------------- 路径与常量 ----------------

BASE_DIR = os.environ.get("MORI_BRAIN_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
JSON_PATH = os.path.join(BASE_DIR, "timeline.json")
MD_PATH = os.path.join(BASE_DIR, "01_TIMELINE_LOG.md")
HOST = "127.0.0.1"
BASE = (os.environ.get("MORI_BRAIN_BASE") or _CFG.get("base_path") or "").rstrip("/")
UPLOAD_DIR = os.environ.get("MORI_UPLOAD_DIR") or _CFG.get("upload_dir") or os.path.join(BASE_DIR, "files")
MAX_UPLOAD = 50 * 1024 * 1024
PORT = int(os.environ.get("MORI_BRAIN_PORT") or _CFG.get("port") or 8765)
MAX_TEXT_LEN = 5000

BJ = timezone(timedelta(hours=8))  # 北京时间 UTC+8
LOCK = threading.RLock()  # 写文件锁（多线程下保护 JSON 的读改写）


# ---------------- 存储 ----------------

def load_records():
    """读出全部记录（新记录在后）。文件不存在或损坏时返回空列表。"""
    if not os.path.exists(JSON_PATH):
        return []
    try:
        with open(JSON_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (ValueError, OSError):
        return []
    records = data if isinstance(data, list) else []
    for rec in records:
        if isinstance(rec, dict) and not rec.get("id"):
            rec["id"] = uuid.uuid4().hex[:12]
    return records


def save_all(records):
    """整体重写 JSON 与 Markdown（编辑/删除后保持一致）。"""
    os.makedirs(BASE_DIR, exist_ok=True)
    with LOCK:
        tmp = JSON_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(records, f, ensure_ascii=False, indent=2)
        os.replace(tmp, JSON_PATH)
        with open(MD_PATH, "w", encoding="utf-8") as f:
            f.write(render_markdown(records))


def save_record(rec):
    with LOCK:
        records = load_records()
        records.append(rec)
        save_all(records)



def _safe_name(name):
    name = os.path.basename((name or "").replace("\\", "/"))
    name = re.sub(r"[\x00-\x1f]", "", name).strip()
    if name in ("", ".", ".."):
        name = "upload.bin"
    return name[:180]


def _save_upload(raw, ctype):
    from email.parser import BytesParser
    from email.policy import default
    header = ("Content-Type: " + ctype + "\r\nMIME-Version: 1.0\r\n\r\n").encode("utf-8")
    msg = BytesParser(policy=default).parsebytes(header + raw)
    saved = []
    for part in msg.iter_parts():
        filename = part.get_filename()
        if not filename:
            continue
        data = part.get_payload(decode=True) or b""
        name = _safe_name(filename)
        dest = os.path.join(UPLOAD_DIR, name)
        if os.path.exists(dest):
            name = time.strftime("%Y%m%d-%H%M%S-") + name
            dest = os.path.join(UPLOAD_DIR, name)
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)
        os.chmod(dest, 0o644)
        saved.append({"name": name, "size": len(data)})
    return saved

def make_record(author, tag, text):
    now = datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S")
    return {"id": uuid.uuid4().hex[:12], "time": now, "author": author,
            "tag": tag, "text": text}


# ---------------- 渲染 ----------------

def render_markdown(records):
    out = ["# Mori Brain · 时间线", ""]
    for rec in reversed(records):  # 新的在前
        out.append("## " + rec["time"] + " · " + rec["author"] + " · 【" + rec["tag"] + "】")
        out.append("")
        out.append(rec["text"])
        out.append("")
    return "\n".join(out)


def render_html(records, read_token, admin=False, admin_token=""):
    cards = []
    for rec in reversed(records):
        text_html = html.escape(rec["text"]).replace("\n", "<br>")
        rid = html.escape(rec.get("id", ""), quote=True)
        meta = ('<div class="meta"><span class="time">' + html.escape(rec["time"]) + "</span>"
                '<span class="author">' + html.escape(rec["author"]) + "</span>"
                '<span class="tag">' + html.escape("【" + rec["tag"] + "】") + "</span></div>")
        payload = html.escape(json.dumps({"id": rec.get("id", ""), "tag": rec["tag"],
                                          "text": rec["text"]}, ensure_ascii=False), quote=True)
        dots = '<button class="dots" type="button" aria-label="更多">···</button>' if admin else ''
        actions = ('<div class="actions" hidden>'
                   '<button type="button" data-act="edit">编辑</button>'
                   '<button type="button" data-act="copy">复制</button></div>') if admin else ''
        cards.append('<div class="card" data-id="' + rid + '" data-rec="' + payload + '">'
                     + dots + meta + '<div class="text">' + text_html + "</div>" + actions + "</div>")
    body = "\n".join(cards) if cards else '<p class="empty">还没有记录。</p>'
    raw_link = BASE + "/raw?token=" + html.escape(read_token, quote=True)
    refresh = '' if admin else '<meta http-equiv="refresh" content="120">'
    page = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
""" + refresh + """
<title>Mori Brain · 记忆窗口</title>
<style>
body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
  max-width: 720px; margin: 0 auto; padding: 24px 16px 80px;
  background: #fafafa; color: #222; line-height: 1.6; }
h1 { font-size: 22px; margin: 0 0 4px; }
.sub { color: #888; font-size: 13px; margin: 0 0 24px; }
.sub a { color: #888; }
.card { position: relative; background: #fff; border: 1px solid #eee; border-radius: 12px;
  padding: 16px; margin-bottom: 12px; }
.meta { font-size: 12px; color: #999; margin-bottom: 6px; padding-right: 28px; }
.meta .author { color: #fff; background: #555; border-radius: 4px;
  padding: 1px 6px; margin-left: 8px; }
.meta .tag { color: #2f6fed; margin-left: 8px; }
.text { white-space: pre-wrap; word-break: break-word; }
.empty { color: #999; }
.dots { position: absolute; top: 8px; right: 8px; border: 0; background: transparent;
  color: #bbb; font-size: 18px; line-height: 1; padding: 4px 8px; cursor: pointer; border-radius: 8px; }
.dots:hover { color: #666; background: #f4f4f4; }
.actions { display: flex; gap: 16px; margin-top: 10px; padding-left: 2px; }
.actions button { border: 0; background: transparent; font-size: 12px; color: #8a8a8a;
  padding: 2px 0; cursor: pointer; }
.actions button:hover { color: #444; }
.editor textarea { width: 100%; box-sizing: border-box; border: 1px solid #e2e2e2;
  border-radius: 10px; padding: 10px; font: inherit; color: #222; resize: none;
  min-height: 84px; outline: none; }
.editor textarea:focus { border-color: #9db0ff; }
.tag-input { width: 160px; border: 1px solid #e2e2e2; border-radius: 8px;
  padding: 5px 9px; font-size: 12px; margin-top: 8px; outline: none; }
.edit-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; }
.edit-actions button { border: 0; border-radius: 999px; padding: 6px 14px;
  font-size: 12px; cursor: pointer; }
.edit-actions .save { background: #5b6cff; color: #fff; }
.edit-actions .cancel { background: #f1f1f1; color: #555; }
.toast { position: fixed; left: 50%; transform: translateX(-50%) translateY(10px);
  bottom: 26px; background: rgba(35,35,35,.92); color: #fff; padding: 10px 18px;
  border-radius: 999px; font-size: 13px; opacity: 0; pointer-events: none;
  transition: opacity .25s, transform .25s; z-index: 9999; }
.toast.on { opacity: 1; transform: translateX(-50%) translateY(0); }
</style>
</head>
<body>
<h1>Mori Brain · 记忆窗口</h1>
<p class="sub">各 AI 的共享记忆 · <a href="RAWLINK">纯文本版 /raw</a>""" + ("" if admin else " · 每 120 秒自动刷新") + """</p>
BODY
<datalist id="taglist">
<option value="哈基米杂货铺"></option><option value="学习与课程"></option>
<option value="GitHub项目"></option><option value="日常灵感"></option>
</datalist>
<div class="toast" id="toast"></div>
<script>
var ADMIN = "ADMINTOKEN";
var BASE = "BASEPATH";
function toast(msg) {
  var t = document.getElementById('toast');
  t.textContent = msg; t.classList.add('on');
  clearTimeout(window.__tt);
  window.__tt = setTimeout(function(){ t.classList.remove('on'); }, 2000);
}
function post(path, payload) {
  return fetch(BASE + path, {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload)}).then(function(r){ return r.json(); });
}
document.addEventListener('click', function(ev) {
  var card = ev.target.closest('.card');
  if (!card) return;
  if (ev.target.closest('.dots')) {
    var a = card.querySelector('.actions');
    if (a) a.hidden = !a.hidden;
    return;
  }
  var act = ev.target.closest('[data-act]');
  if (!act) return;
  var kind = act.getAttribute('data-act');
  var rec = JSON.parse(card.getAttribute('data-rec'));
  if (kind === 'copy') {
    navigator.clipboard.writeText(rec.text).then(function(){ toast('已复制'); },
      function(){ toast('复制失败'); });
  } else if (kind === 'edit') {
    startEdit(card, rec);
  }
});
function startEdit(card, rec) {
  if (card.querySelector('.editor')) return;
  var textEl = card.querySelector('.text');
  textEl.hidden = true;
  var ed = document.createElement('div'); ed.className = 'editor';
  var ta = document.createElement('textarea'); ta.value = rec.text;
  var tag = document.createElement('input'); tag.className = 'tag-input';
  tag.value = rec.tag; tag.setAttribute('list', 'taglist');
  var row = document.createElement('div'); row.className = 'edit-actions';
  var cancel = document.createElement('button'); cancel.className = 'cancel'; cancel.textContent = '取消';
  var save = document.createElement('button'); save.className = 'save'; save.textContent = '保存';
  row.appendChild(cancel); row.appendChild(save);
  ed.appendChild(ta); ed.appendChild(tag); ed.appendChild(row);
  card.appendChild(ed);
  ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length);
  function autoGrow(){ ta.style.height = 'auto'; ta.style.height = ta.scrollHeight + 'px'; }
  ta.addEventListener('input', autoGrow); autoGrow();
  function close(){ ed.remove(); textEl.hidden = false; }
  cancel.addEventListener('click', close);
  function doSave() {
    var payload = {token: ADMIN, id: rec.id, text: ta.value, tag: tag.value};
    post('/edit', payload).then(function(d){
      if (!d.ok) { toast(d.error || '保存失败'); return; }
      rec.text = d.record.text; rec.tag = d.record.tag;
      card.setAttribute('data-rec', JSON.stringify(rec));
      textEl.innerHTML = d.record.text.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').split(String.fromCharCode(10)).join('<br>');
      card.querySelector('.tag').textContent = '【' + d.record.tag + '】';
      close(); toast('已保存');
    });
  }
  save.addEventListener('click', doSave);
  ta.addEventListener('keydown', function(e){
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); doSave(); }
  });
}
</script>
</body>
</html>"""
    page = page.replace("RAWLINK", raw_link).replace("BODY", body)
    if admin:
        page = page.replace("ADMINTOKEN", admin_token).replace("BASEPATH", BASE)
    return page


# ---------------- HTTP 处理 ----------------

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # 不打访问日志，保持安静

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False),
                   "application/json; charset=utf-8")

    def _write_from(self, author, tag, text):
        """校验通过后写入一条记录，返回 (ok, record_or_error)。"""
        tag = (tag or "").strip()
        text = (text or "").strip()
        if not tag or not text:
            return False, "tag 和 text 都不能为空"
        if len(text) > MAX_TEXT_LEN:
            return False, "text 太长，最多 %d 字" % MAX_TEXT_LEN
        rec = make_record(author, tag, text)
        save_record(rec)
        return True, rec

    def _quick_write(self, q):
        token = q.get("token", [""])[0]
        author = TOKENS.get(token)
        if not author:
            return self._send(403, "<h1>403</h1><p>写入口令不对。</p>")
        ok, result = self._write_from(
            author, q.get("tag", [""])[0], q.get("text", [""])[0])
        if not ok:
            return self._send(400, "<h1>400</h1><p>" + html.escape(result) + "</p>")
        rec = result
        page = ("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
                "<title>已记录 · Mori Brain</title></head><body>"
                "<h1>已记录</h1>"
                "<p>" + html.escape(rec["time"]) + " · " + html.escape(rec["author"]) + " · 【" + html.escape(rec["tag"]) + "】</p>"
                "<p>" + html.escape(rec["text"]).replace("\n", "<br>") + "</p></body></html>")
        return self._send(200, page)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if BASE and (path == BASE or path.startswith(BASE + "/")):
            path = path[len(BASE):] or "/"
        q = parse_qs(parsed.query)
        if path == "/healthz":
            return self._send_json(200, {"ok": True})
        if path == "/quick_write":
            return self._quick_write(q)
        token = q.get("token", [""])[0]
        admin = bool((ADMIN_TOKEN and token == ADMIN_TOKEN) or
                     self.headers.get("X-Mori-Admin") == "1")
        if not admin and token not in (READ_TOKEN, ADMIN_TOKEN):
            return self._send(403, "<h1>403</h1><p>只读口令不对。</p>")
        if path == "/":
            return self._send(200, render_html(load_records(), READ_TOKEN, admin, ADMIN_TOKEN))
        if path == "/raw":
            return self._send(200, render_markdown(load_records()),
                               "text/markdown; charset=utf-8")
        return self._send(404, "<h1>404</h1><p>没有这个地址。</p>")

    def do_POST(self):
        parsed = urlparse(self.path)
        post_path = parsed.path
        if BASE and (post_path == BASE or post_path.startswith(BASE + "/")):
            post_path = post_path[len(BASE):] or "/"
        if post_path not in ("/write", "/edit", "/delete", "/files/upload", "/files/delete"):
            return self._send_json(404, {"ok": False, "error": "not found"})
        if post_path == "/files/upload":
            ctype = self.headers.get("Content-Type", "")
            if not ctype.startswith("multipart/form-data"):
                return self._send_json(400, {"ok": False, "error": "需要 multipart/form-data"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0:
                return self._send_json(400, {"ok": False, "error": "空文件"})
            if length > MAX_UPLOAD:
                return self._send_json(413, {"ok": False, "error": "文件太大，上限 50MB"})
            raw = self.rfile.read(length)
            saved = _save_upload(raw, ctype)
            if not saved:
                return self._send_json(400, {"ok": False, "error": "没有找到文件字段"})
            return self._send_json(200, {"ok": True, "files": saved})

        if post_path == "/files/delete":
            try:
                _n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                _n = 0
            try:
                _body = json.loads(self.rfile.read(_n).decode("utf-8")) if _n else {}
            except (ValueError, UnicodeDecodeError):
                return self._send_json(400, {"ok": False, "error": "invalid json"})
            name = _safe_name(str(_body.get("name") or ""))
            dest = os.path.join(UPLOAD_DIR, name)
            if not os.path.abspath(dest).startswith(os.path.abspath(UPLOAD_DIR) + os.sep):
                return self._send_json(400, {"ok": False, "error": "非法文件名"})
            if not os.path.exists(dest):
                return self._send_json(404, {"ok": False, "error": "文件不存在"})
            os.remove(dest)
            return self._send_json(200, {"ok": True, "name": name})

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._send_json(400, {"ok": False, "error": "invalid json"})
        if not isinstance(body, dict):
            return self._send_json(400, {"ok": False, "error": "invalid json"})

        if post_path == "/write":
            author = TOKENS.get(str(body.get("token") or ""))
            if not author:
                return self._send_json(403, {"ok": False, "error": "bad token"})
            ok, result = self._write_from(
                author, str(body.get("tag") or ""), str(body.get("text") or ""))
            if not ok:
                return self._send_json(400, {"ok": False, "error": result})
            return self._send_json(200, {"ok": True, "record": result})

        if not ADMIN_TOKEN or str(body.get("token") or "") != ADMIN_TOKEN:
            return self._send_json(403, {"ok": False, "error": "bad admin token"})
        rid = str(body.get("id") or "")
        records = load_records()
        idx = next((i for i, r in enumerate(records) if r.get("id") == rid), None)
        if idx is None:
            return self._send_json(404, {"ok": False, "error": "record not found"})
        if post_path == "/delete":
            removed = records.pop(idx)
            save_all(records)
            return self._send_json(200, {"ok": True, "removed": removed})
        text = body.get("text")
        tag = body.get("tag")
        if text is not None:
            text = str(text).strip()
            if not text:
                return self._send_json(400, {"ok": False, "error": "text 不能为空"})
            if len(text) > MAX_TEXT_LEN:
                return self._send_json(400, {"ok": False, "error": "text 太长"})
            records[idx]["text"] = text
        if tag is not None:
            tag = str(tag).strip()
            if not tag:
                return self._send_json(400, {"ok": False, "error": "tag 不能为空"})
            records[idx]["tag"] = tag
        save_all(records)
        return self._send_json(200, {"ok": True, "record": records[idx]})




def main():
    os.makedirs(BASE_DIR, exist_ok=True)
    save_all(load_records())  # 启动时补齐旧记录的 id 并重写日志
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print("Mori Brain listening on %s:%d" % (HOST, PORT), flush=True)
    print("data dir: %s" % BASE_DIR, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
