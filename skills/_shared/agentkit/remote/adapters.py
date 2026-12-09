"""Remote results that need more than passing stdout through: computer-use screenshots fetched back."""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

from . import ssh


def _fetch_shot(host, remote):
    if not isinstance(remote, str) or not remote or "\x00" in remote:
        raise ValueError("computer-use: screenshot path must be a non-empty string")
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "remote-host" / "shots"
    cache.mkdir(parents=True, exist_ok=True)
    os.chmod(cache, 0o700)
    suffix = Path(remote).suffix
    if suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        suffix = ".png"
    dest = cache / (uuid.uuid4().hex + suffix)
    # The file bytes stay off stdout. The same real ssh handles config and auth.
    script = ssh.PRELUDE + "cat -- " + ssh.remote_dir(remote) + "\n"
    fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        done = subprocess.run(ssh.remote_argv(host), input=script.encode(), stdout=stream)
    ssh.ssh_hint(done.returncode, host)
    if done.returncode:
        dest.unlink(missing_ok=True)
        return None, done.returncode
    return str(dest), 0


def _write_stdout(value):
    if isinstance(value, bytes):
        value = value.decode(errors="replace")
    sys.stdout.write(value)
    sys.stdout.flush()


def _node_row(element):
    return "\t".join(str(element.get(key, "")) for key in ("idx", "role", "label", "axid", "value"))


def _snapshot_text(data):
    if data.get("app"):
        print("APP " + str(data["app"]))
    if data.get("path"):
        print("SHOT " + data["path"])
    elif data.get("screenshot", {}).get("requested") and not data.get("screenshot", {}).get("ok"):
        print("SHOT 失败：" + str(data["screenshot"].get("error") or "未知原因"))
    if data.get("snapshot"):
        print("SNAPSHOT " + data["snapshot"])
    if data.get("mode") == "diff":
        if not data.get("changed"):
            print("DIFF 无变化")
        else:
            added, removed = data.get("added", []), data.get("removed", [])
            print(f"DIFF +{len(added)}新增 / -{len(removed)}消失")
            for prefix, rows in (("+", added), ("-", removed)):
                for row in rows:
                    if isinstance(row, dict):
                        print(prefix + " " + _node_row(row))
    else:
        for row in data.get("elements", []):
            if isinstance(row, dict):
                print(_node_row(row))
    if data.get("warning"):
        print(data["warning"])


def _computer_use_capture(host, args):
    from .target import command_script, _error
    action = next(word for word in args if word in ("snap", "shot"))
    requested_json = "--json" in args[:args.index("--")] if "--" in args else "--json" in args
    remote_args = args if requested_json else ["--json", *args]
    done = ssh.run_remote(host, command_script("computer-use", remote_args), capture="stdout")
    if done.returncode:
        if requested_json and done.stdout:
            try:
                json.loads(done.stdout)
            except (ValueError, UnicodeDecodeError):
                _error("computer-use", "remote command failed without valid JSON", done.returncode, True)
            else:
                _write_stdout(done.stdout)
        elif requested_json:
            _error("computer-use", "remote command failed", done.returncode, True)
        else:
            print(f"computer-use: remote {action} failed (exit {done.returncode})", file=sys.stderr)
        return done.returncode
    try:
        data = json.loads(done.stdout)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("computer-use: remote --json output is not valid JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("computer-use: remote --json output must be an object")
    if data.get("ok") is False:
        _error("computer-use", str(data.get("error") or "remote snapshot failed"), data.get("code") or 1, requested_json)
        return data.get("code") or 1
    key = "shot" if action == "snap" else "path"
    remote = data.get(key)
    if remote:
        path, code = _fetch_shot(host, remote)
        if code:
            _error("computer-use", "screenshot download failed", code, requested_json)
            return code
        data["remotePath"], data[key], data["path"] = remote, path, path
    elif action == "shot":
        raise ValueError("computer-use: remote shot JSON has no path")
    if requested_json:
        print(json.dumps(data, ensure_ascii=False))
    elif action == "shot":
        print(data["path"])
    else:
        _snapshot_text(data)
    return 0
