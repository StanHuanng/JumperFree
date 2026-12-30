"""Preview changes to a single Mini registration. Never replace an unrelated server."""
import json
import os
import shutil
import subprocess
import sys
import tomllib
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

SERVER = "jumperfree_mini"
PREVIOUS = "jumperfree_revc"
FOLDER = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "JumperFree" / "Studio"


def write_file(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    tmp = Path(f.name)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def command():
    return [sys.executable] if getattr(sys, "frozen", False) else [
        sys.executable, str(Path(__file__).with_name("host.py").resolve())]


def executable(device):
    cmd, *args = command()
    args += ["--port", device["port"]]
    if device["serial"]:
        args += ["--serial", device["serial"]]
    return {"command": cmd, "args": args}


def claude_binary():
    # Use the installed program directly, never run a shell wrapper or a project-local command.
    candidates = [Path.home()/".local/bin/claude.exe"]
    if os.getenv("APPDATA"):
        candidates.append(Path(os.environ["APPDATA"])/"npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe")
    return next((p for p in candidates if p.is_absolute() and p.is_file()), None)


def paths():
    return {"Codex": Path(os.getenv("CODEX_HOME") or Path.home()/".codex") / "config.toml",
            "Cursor": Path.home() / ".cursor" / "mcp.json",
            "Claude Code": Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home()) / ".claude.json"}


def clients():
    c = paths()
    return {"Codex": bool(shutil.which("codex") or c["Codex"].parent.exists()),
            "Claude Code": bool(claude_binary()),
            "Cursor": bool(shutil.which("cursor") or c["Cursor"].parent.exists())}


def snippet(client, entry, name=SERVER):
    if client == "Codex":
        return f"[mcp_servers.{name}]\n" + "\n".join(
            k + " = " + json.dumps(entry[k], ensure_ascii=False) for k in ("command","args"))
    return json.dumps({"mcpServers": {name:entry}}, ensure_ascii=False, indent=2)


def same_entry(old, entry):
    if not isinstance(old, dict) or old.get("enabled", True) is not True:
        return False
    if os.path.normcase(str(old.get("command",""))) != os.path.normcase(entry["command"]):
        return False
    old_args, args = old.get("args"), entry["args"]
    if old_args == args:
        return True
    # A registered Mini can move between USB sockets. Host resolves it by serial.
    return (isinstance(old_args, list) and len(args) == 4 and args[2] == "--serial"
            and old_args[:1] == ["--port"] and old_args[2:] == args[2:])


def matches(device):
    clients = []
    for name, path in paths().items():
        try:
            data = path.read_text(encoding="utf-8-sig")
            servers = (tomllib.loads(data).get("mcp_servers", {}) if name == "Codex"
                       else json.loads(data).get("mcpServers", {}))
            if same_entry(servers.get(SERVER), executable(device)):
                clients.append(name)
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return clients


def merge(client, data, entry):
    original = data.decode("utf-8-sig")
    is_toml = client == "Codex"
    doc = (tomllib.loads(original) if is_toml else json.loads(original)) if original.strip() else {}
    servers = doc.setdefault("mcp_servers" if is_toml else "mcpServers", {})
    key = PREVIOUS if PREVIOUS in servers and SERVER not in servers else SERVER
    old = servers.get(key)
    if key == SERVER and same_entry(old,entry):
        return data, "same", "jumperfree" in servers
    if key in servers and (not isinstance(old,dict) or set(old) != {"command","args"}):
        raise ValueError("已有自定义配置，请手动合并。")
    if key == PREVIOUS:
        if not same_entry(old, entry):
            raise ValueError("已有其他设备配置，请手动合并。")
        del servers[key]
    servers[SERVER] = entry
    if is_toml:
        new = snippet(client,entry,SERVER)
        if old:
            before = snippet(client,old,key)
            body = original.replace("\r\n","\n")
            if body.count(before) != 1:
                raise ValueError("请手动合并已有配置。")
            body = body.replace(before,new)
            if "\r\n" in original:
                body = body.replace("\n","\r\n")
        else:
            body = original.rstrip("\r\n") + "\n\n" + new + "\n"
        if tomllib.loads(body) != doc:
            raise ValueError("请手动合并 TOML。")
    else:
        body = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    return body.encode("utf-8"), "replace" if old else "add", "jumperfree" in servers


class Registration:
    def __init__(self):
        self.pending = None

    def preview(self, client, device):
        self.pending = None
        entry = executable(device)
        answer = dict(text=snippet(client, entry), mode="copy")
        if client not in paths():
            return answer
        path = paths()[client]
        answer["path"] = str(path)
        if client == "Claude Code":
            if client in matches(device):
                return dict(mode="same")
            binary = claude_binary()
            if not binary:
                return dict(mode="missing")
            # Never copy or rewrite the client's account file. The CLI owns this edit.
            try:
                config = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
                if any(key in config.get("mcpServers", {}) for key in (SERVER, PREVIOUS)):
                    return dict(mode="conflict")
            except (ValueError, AttributeError, TypeError, OSError):
                return dict(mode="conflict")
            self.pending = (binary, None, None, client, device)
            return dict(mode="add")
        try:
            raw = path.read_bytes() if path.exists() else b""
            updated, mode, legacy = merge(client, raw, entry)
            answer.update(mode=mode, legacy=legacy)
            if mode not in ("same","copy"):
                self.pending = (path,raw,updated,client,device)
        except (ValueError,TypeError,AttributeError,OSError):
            answer["note"] = "已有配置需要手动合并，原文件保持不变。"
        return answer

    def install(self, client, device):
        p, self.pending = self.pending, None
        if not p or p[3:] != (client,device):
            raise ValueError("请重新预览配置。")
        path, raw, updated = p[:3]
        if client == "Claude Code":
            if not path or path != claude_binary():
                raise ValueError("请重新选择应用。")
            entry = executable(device)
            subprocess.run([str(path), "mcp", "add", "--scope", "user", "--transport", "stdio",
                            SERVER, "--", entry["command"], *entry["args"]],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           cwd=Path.home(), timeout=12, check=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if client not in matches(device):
                raise ValueError("请重新接入应用。")
            return dict(backup="")
        if path.is_symlink() or (path.read_bytes() if path.exists() else b"") != raw:
            raise ValueError("配置已变化，请重新预览。")
        backup = None
        if path.exists():
            backup = path.with_name(path.name + datetime.now().strftime(".%Y%m%d-%H%M%S-%f.bak"))
            with backup.open("xb") as f:
                f.write(raw)
        write_file(path, updated)
        if path.read_bytes() != updated:
            raise ValueError("写入后校验失败。")
        return dict(path=str(path), backup=str(backup) if backup else "")
