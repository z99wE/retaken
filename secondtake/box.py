"""Two implementations of the same sandbox contract.

`ArchilBox` is the real thing: one persistent Archil sandbox per conversation,
checkpointed by `pause`, branched by `fork --checkpoint`.

`LocalBox` is a directory that mimics it exactly (pause = copy the tree,
fork = copy the tree) so the product can be developed and tested with no
account and no network.
"""
from __future__ import annotations

import base64
import io
import json
import os
import pathlib
import shutil
import subprocess
import tarfile
import time
import urllib.error
import urllib.request

from . import config
from .config import BOX_ROOT, archil_config, control_url

ARCHIL_BIN = os.environ.get("ST_ARCHIL_BIN", "")


def _archil_argv() -> list:
    if ARCHIL_BIN:
        return [ARCHIL_BIN]
    return ["npx", "-y", "archil@latest"]


def _cli_env() -> dict:
    """The CLI reads ARCHIL_API_KEY/REGION from its environment.

    `.env` is parsed by us, not exported by the shell, so the subprocess would
    otherwise start unauthenticated even though the HTTP path works.
    """
    cfg = archil_config()
    environ = dict(os.environ)
    if cfg["key"]:
        environ["ARCHIL_API_KEY"] = cfg["key"]
    environ["ARCHIL_REGION"] = cfg["region"]
    return environ


def _untar_blob(blob: bytes) -> dict:
    files = {}
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            handle = tar.extractfile(member)
            files[member.name] = handle.read() if handle else b""
    return files


class Box:
    kind = "abstract"

    def run(self, argv, env=None, timeout=120):
        raise NotImplementedError

    def put(self, files):
        raise NotImplementedError

    def get(self, paths):
        raise NotImplementedError

    def pause(self):
        raise NotImplementedError

    def resume(self):
        raise NotImplementedError

    def fork(self, name, checkpoint=None):
        raise NotImplementedError

    def stop(self):
        raise NotImplementedError

    def delete(self):
        raise NotImplementedError

    def status(self):
        raise NotImplementedError


class ArchilBox(Box):
    kind = "archil"

    def __init__(self, sandbox_id, name, status="running"):
        self.id = sandbox_id
        self.name = name
        self._status = status

    # -- control plane -------------------------------------------------
    def _req(self, method, path, payload=None, timeout=120):
        cfg = archil_config()
        if not cfg["key"]:
            raise SystemExit(
                "ARCHIL_API_KEY is not set. Put it in .env or use --local."
            )
        url = control_url(path)
        data = None
        headers = {"Authorization": "Bearer %s" % cfg["key"]}
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
                status = response.status
        except urllib.error.HTTPError as exc:
            body = exc.read()
            status = exc.code
        try:
            doc = json.loads(body)
        except ValueError:
            doc = {"raw": body.decode(errors="replace")}
        if status >= 300 or not doc.get("success", True):
            err = doc.get("error") or doc.get("raw") or body.decode(errors="replace")
            raise RuntimeError("archil %s %s failed (%s): %s" % (method, path, status, err))
        return doc.get("data", doc)

    def _wait(self, statuses, timeout=180):
        deadline = time.time() + timeout
        while time.time() < deadline:
            data = self._req("GET", "/api/sandboxes/%s" % self.id)
            status = data.get("status", "")
            if status in statuses:
                self._status = status
                return data
            if status in ("failed", "exited"):
                raise RuntimeError("sandbox %s went %s" % (self.name, status))
            time.sleep(1.5)
        raise RuntimeError("sandbox %s did not reach %s in %ss" % (self.name, statuses, timeout))

    # -- contract ------------------------------------------------------
    def _ensure_running(self, timeout=180):
        """A Free-plan sandbox auto-pauses at its session cap; wake it first."""
        status = self.status()
        if status == "running":
            return
        if status in ("pending", "starting", "resuming"):
            self._wait(("running",), timeout=timeout)
            return
        if status == "pausing":
            self._wait(("paused",), timeout=timeout)
            status = "paused"
        if status == "paused":
            self.resume()
            return
        raise RuntimeError(
            "sandbox %s is %s; a stopped sandbox cannot be resumed — recreate the session"
            % (self.name, status))

    def run(self, argv, env=None, timeout=180):
        self._ensure_running()
        cmd = _archil_argv() + [
            "--region", archil_config()["region"],
            "sandbox", "run", "-o", "json",
        ]
        for key, value in (env or {}).items():
            cmd += ["--env", "%s=%s" % (key, value)]
        cmd += ["--timeout", str(timeout), self.name, "--"]
        cmd += list(argv)
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout + 60, env=_cli_env())
        payload = None
        if proc.stdout.strip():
            try:
                payload = json.loads(proc.stdout)
            except ValueError:
                payload = None
        if isinstance(payload, dict) and ("stdout" in payload or "exitCode" in payload):
            status = payload.get("status", "completed")
            code = payload.get("exitCode")
            if code is None:
                code = 0 if status == "completed" else 1
            return {
                "exit": code,
                "stdout": payload.get("stdout", "") or "",
                "stderr": payload.get("stderr", "") or payload.get("exitReason", "") or "",
            }
        return {"exit": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}

    def put(self, files):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
            for rel, content in files.items():
                if isinstance(content, str):
                    content = content.encode()
                info = tarfile.TarInfo(rel)
                info.size = len(content)
                info.mode = 0o644
                tar.addfile(info, io.BytesIO(content))
        blob = base64.b64encode(buffer.getvalue()).decode()
        command = "mkdir -p %s && echo %s | base64 -d | tar xz -C %s" % (
            BOX_ROOT, blob, BOX_ROOT)
        result = self.run(["sh", "-c", command], timeout=180)
        if result["exit"] != 0:
            raise RuntimeError("upload failed: %s" % (result["stderr"] or result["stdout"]))
        return result

    def get(self, paths):
        relative = []
        box_root = BOX_ROOT.strip("/")
        for path in paths:
            rel = path.lstrip("/")
            if rel.startswith(box_root + "/"):
                rel = rel[len(box_root) + 1:]
            relative.append(rel or ".")
        targets = " ".join(relative)
        command = "cd %s && tar czf - %s 2>/dev/null | base64" % (BOX_ROOT, targets)
        result = self.run(["sh", "-c", command], timeout=120)
        raw = "".join(result["stdout"].split())
        if result["exit"] != 0 or not raw:
            raise RuntimeError("read failed: %s" % (result["stderr"] or result["stdout"]))
        return _untar_blob(base64.b64decode(raw))

    def pause(self):
        """Snapshot memory + disk. Returns the checkpoint name, committed and ready to fork."""
        self._req("POST", "/api/sandboxes/%s/pause" % self.id)
        data = self._wait(("paused",), timeout=180)
        checkpoint = data.get("checkpoint")
        self._status = "paused"
        if not checkpoint:
            raise RuntimeError("pause returned no checkpoint for %s" % self.name)
        return checkpoint

    def resume(self):
        self._req("POST", "/api/sandboxes/%s/resume" % self.id)
        self._wait(("running",))
        return self

    def fork(self, name, checkpoint=None):
        payload = {"name": name}
        if checkpoint:
            payload["checkpoint"] = checkpoint
        data = self._req(
            "POST", "/api/sandboxes/%s/fork?wait=true" % self.id, payload, timeout=300)
        box = ArchilBox(data.get("sandbox_id"), data.get("name", name),
                        data.get("status", "pending"))
        if box._status != "running":
            box._wait(("running",))
        return box

    def stop(self):
        self._req("POST", "/api/sandboxes/%s/stop?wait=true" % self.id, {}, timeout=300)
        self._status = "stopped"

    def delete(self):
        try:
            self._req("DELETE", "/api/sandboxes/%s" % self.id)
        except RuntimeError:
            self.stop()
            self._req("DELETE", "/api/sandboxes/%s" % self.id)

    def status(self):
        return self._req("GET", "/api/sandboxes/%s" % self.id).get("status", "unknown")


class LocalBox(Box):
    kind = "local"

    def __init__(self, name):
        self.name = name
        self.id = "local-%s" % name
        self.root = config.STATE_DIR / "local" / name
        self.root.mkdir(parents=True, exist_ok=True)

    def run(self, argv, env=None, timeout=180):
        environ = dict(os.environ)
        environ.update(env or {})
        environ["ST_ROOT"] = str(self.root)
        proc = subprocess.run(
            list(argv), cwd=str(self.root), env=environ,
            capture_output=True, text=True, timeout=timeout)
        return {"exit": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}

    def put(self, files):
        for rel, content in files.items():
            target = self.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                target.write_bytes(content)
            else:
                target.write_text(content)

    def get(self, paths):
        out = {}
        for rel in paths:
            source = self.root / rel
            if source.is_dir():
                for child in sorted(source.rglob("*")):
                    if child.is_file():
                        out[str(child.relative_to(self.root))] = child.read_bytes()
            elif source.exists():
                out[rel] = source.read_bytes()
        return out

    def _snapshots(self):
        return config.STATE_DIR / "local" / "_snapshots" / self.name

    def pause(self):
        index = len(list(self._snapshots().glob("*"))) + 1
        label = "chk-%03d" % index
        target = self._snapshots() / label
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(self.root, target)
        return label

    def resume(self):
        return self

    def fork(self, name, checkpoint=None):
        child = LocalBox(name)
        source = self._snapshots() / checkpoint if checkpoint else self.root
        if child.root.exists():
            shutil.rmtree(child.root)
        shutil.copytree(source, child.root)
        return child

    def stop(self):
        return None

    def delete(self):
        if self.root.exists():
            shutil.rmtree(self.root)

    def status(self):
        return "running"


def open_box(name, kind):
    if kind == "local":
        return LocalBox(name)
    box = ArchilBox(None, name)
    data = box._req("GET", "/api/sandboxes/%s" % name)
    box.id = data["sandbox_id"]
    box._status = data.get("status", "running")
    return box
