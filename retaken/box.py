"""Standardized VM / sandbox contract with four interchangeable providers:

  1. `ArchilBox`: real Archil cloud micro-VMs (`pause` commits CoW checkpoints).
  2. `DockerBox`: Docker / OrbStack / Podman containers (`docker commit` + `docker pause`).
  3. `HttpVmBox`: standardized HTTP VM Adapter v1 (bring any remote VM control URL).
  4. `LocalBox`:  zero-cost local directory snapshots (`pause` copies tree + tracks state).
"""
from __future__ import annotations

import base64
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import tarfile
import time
import urllib.error
import urllib.request

from . import config
from .config import BOX_ROOT, archil_config, control_url, docker_config, http_vm_config

ARCHIL_BIN = os.environ.get("ST_ARCHIL_BIN", "")
DOCKER_BIN = os.environ.get("ST_DOCKER_BIN", "")


def _archil_argv() -> list:
    if ARCHIL_BIN:
        return [ARCHIL_BIN]
    found = shutil.which("archil")
    if found:
        return [found]
    npx_cache = pathlib.Path.home() / ".npm" / "_npx"
    if npx_cache.exists():
        for candidate in sorted(npx_cache.glob("*/node_modules/.bin/archil"), reverse=True):
            if candidate.exists():
                return [str(candidate)]
    return ["npx", "-y", "archil@latest"]


def _cli_env() -> dict:
    """The CLI reads ARCHIL_API_KEY/REGION from its environment."""
    cfg = archil_config()
    environ = dict(os.environ)
    if cfg["key"]:
        environ["ARCHIL_API_KEY"] = cfg["key"]
    environ["ARCHIL_REGION"] = cfg["region"]
    if cfg.get("base"):
        environ["ARCHIL_BASE_URL"] = cfg["base"]
    return environ


def _docker_argv() -> list:
    if DOCKER_BIN:
        return [DOCKER_BIN]
    found = shutil.which("docker")
    if found:
        return [found]
    for candidate in (
        pathlib.Path.home() / ".docker" / "bin" / "docker",
        pathlib.Path("/usr/local/bin/docker"),
        pathlib.Path("/opt/homebrew/bin/docker"),
    ):
        if candidate.exists():
            return [str(candidate)]
    raise RuntimeError("docker CLI not found — install Docker / OrbStack or switch VM provider")


def _docker_env() -> dict:
    cfg = docker_config()
    environ = dict(os.environ)
    if cfg.get("host"):
        environ["DOCKER_HOST"] = cfg["host"]
    return environ


def _tar_bytes(files: dict) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for rel, content in files.items():
            if isinstance(content, str):
                content = content.encode()
            info = tarfile.TarInfo(rel.lstrip("/"))
            info.size = len(content)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def _untar_blob(blob: bytes) -> dict:
    files = {}
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            handle = tar.extractfile(member)
            files[member.name] = handle.read() if handle else b""
    return files


def _normalize_rel_paths(paths) -> list:
    relative = []
    box_root = BOX_ROOT.strip("/")
    for path in paths:
        rel = path.lstrip("/")
        if rel.startswith(box_root + "/"):
            rel = rel[len(box_root) + 1:]
        relative.append(rel or ".")
    return relative


def _posix_read_tar_cmd(box_root: str, paths) -> str:
    quoted = " ".join("'%s'" % p.replace("'", "'\\''") for p in _normalize_rel_paths(paths))
    return (
        "cd %s && existing=''; "
        "for p in %s; do [ -e \"$p\" ] && existing=\"$existing '$p'\"; done; "
        "[ -z \"$existing\" ] && exit 0; "
        "eval tar czf - $existing 2>/dev/null | base64"
    ) % (box_root, quoted)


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
                "ARCHIL_API_KEY is not set. Add your key in Keys (BYOK) or choose another VM backend."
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

    @classmethod
    def create(cls, name, image=None):
        cfg = archil_config()
        payload = {"name": name, "base_image": image or cfg.get("image") or config.DEFAULT_IMAGE}
        data = cls(None, name)._req("POST", "/api/sandboxes?wait=true", payload, timeout=300)
        box = cls(data.get("sandbox_id"), data.get("name", name), data.get("status", "pending"))
        if box.status() != "running":
            box._wait(("running",))
        return box

    # -- contract ------------------------------------------------------
    def _ensure_running(self, timeout=180):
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

    @classmethod
    def list_sandboxes(cls, limit=50):
        data = cls(None, "list")._req("GET", "/api/sandboxes?limit=%d" % limit, timeout=20)
        return data.get("sandboxes", []) if isinstance(data, dict) else []

    @classmethod
    def delete_id(cls, sandbox_id, name=""):
        cls(sandbox_id, name or sandbox_id).delete()

    def run(self, argv, env=None, timeout=180):
        self._ensure_running()
        cfg = archil_config()
        cmd = _archil_argv() + ["--region", cfg["region"]]
        if cfg.get("base"):
            cmd += ["--base-url", cfg["base"]]
        cmd += ["sandbox", "run", "-o", "json"]
        for key, value in (env or {}).items():
            cmd += ["--env", "%s=%s" % (key, value)]
        cmd += ["--timeout", str(timeout), self.name, "--"] + list(argv)
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout + 60, env=_cli_env())
        payload = None
        stdout_s = (proc.stdout or "").strip()
        if stdout_s:
            try:
                payload = json.loads(stdout_s)
            except ValueError:
                match = re.search(r"\{.*\}", stdout_s, re.S)
                if match:
                    try:
                        payload = json.loads(match.group(0))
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
        err_msg = proc.stderr
        if isinstance(payload, dict) and payload.get("error"):
            err_msg = str(payload.get("error"))
        return {"exit": proc.returncode, "stdout": proc.stdout, "stderr": err_msg}

    def put(self, files):
        blob = base64.b64encode(_tar_bytes(files)).decode()
        command = "mkdir -p %s && echo %s | base64 -d | tar xz -C %s" % (
            BOX_ROOT, blob, BOX_ROOT)
        result = self.run(["sh", "-c", command], timeout=180)
        if result["exit"] != 0:
            raise RuntimeError("upload failed: %s" % (result["stderr"] or result["stdout"]))
        return result

    def get(self, paths):
        result = self.run(["sh", "-c", _posix_read_tar_cmd(BOX_ROOT, paths)], timeout=120)
        raw = "".join((result["stdout"] or "").split())
        if result["exit"] != 0:
            raise RuntimeError("read failed: %s" % (result["stderr"] or result["stdout"]))
        if not raw:
            return {}
        return _untar_blob(base64.b64decode(raw))

    def pause(self):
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
        except RuntimeError as exc:
            if "(404)" in str(exc).lower() or "not found" in str(exc).lower():
                return
            try:
                self.stop()
            except RuntimeError as stop_exc:
                if "(404)" in str(stop_exc).lower() or "not found" in str(stop_exc).lower():
                    return
            try:
                self._req("DELETE", "/api/sandboxes/%s" % self.id)
            except RuntimeError as del_exc:
                if "(404)" in str(del_exc).lower() or "not found" in str(del_exc).lower():
                    return
                raise

    def status(self):
        return self._req("GET", "/api/sandboxes/%s" % self.id).get("status", "unknown")


class DockerBox(Box):
    """Real OS containers via Docker / OrbStack / Podman (`pause` + `commit` fork)."""

    kind = "docker"

    def __init__(self, sandbox_id, name, status="running"):
        self.id = sandbox_id
        self.name = name
        self._status = status

    @classmethod
    def _cli(cls, args, input_bytes=None, timeout=120):
        cmd = _docker_argv() + list(args)
        proc = subprocess.run(
            cmd,
            input=input_bytes,
            capture_output=True,
            text=(input_bytes is None),
            timeout=timeout,
            env=_docker_env(),
        )
        stdout = proc.stdout if isinstance(proc.stdout, str) else proc.stdout.decode(errors="replace")
        stderr = proc.stderr if isinstance(proc.stderr, str) else proc.stderr.decode(errors="replace")
        return {"exit": proc.returncode, "stdout": stdout, "stderr": stderr}

    @classmethod
    def daemon_info(cls):
        res = cls._cli(["info", "--format", "{{.ServerVersion}}"], timeout=10)
        if res["exit"] != 0:
            msg = (res["stderr"] or res["stdout"] or "daemon unavailable").strip()
            raise RuntimeError("docker daemon unreachable: %s" % msg)
        return res["stdout"].strip()

    @classmethod
    def list_sandboxes(cls, limit=50):
        res = cls._cli(
            ["ps", "-a", "--filter", "label=retaken=1", "--format", "{{.ID}}\t{{.Names}}\t{{.State}}"],
            timeout=15,
        )
        if res["exit"] != 0:
            raise RuntimeError("docker ps failed: %s" % (res["stderr"] or res["stdout"]))
        out = []
        for line in res["stdout"].splitlines():
            parts = line.split("\t")
            if len(parts) >= 3:
                state = parts[2].strip().lower()
                if state in ("exited", "dead", "created"):
                    state = "stopped"
                out.append({
                    "sandbox_id": parts[0].strip(),
                    "id": parts[0].strip(),
                    "name": parts[1].strip(),
                    "status": state,
                })
        return out[:limit]

    @classmethod
    def delete_id(cls, sandbox_id, name=""):
        cls(sandbox_id, name or sandbox_id).delete()

    @classmethod
    def create(cls, name, image=None):
        cls.daemon_info()
        cfg = docker_config()
        use_image = image or cfg["image"]
        cls._cli(["rm", "-f", name], timeout=20)
        res = cls._cli([
            "run", "-d", "--name", name, "--label", "retaken=1",
            "-w", BOX_ROOT, use_image,
            "sh", "-c", "mkdir -p %s && while true; do sleep 3600; done" % BOX_ROOT,
        ], timeout=180)
        if res["exit"] != 0:
            raise RuntimeError("docker run failed: %s" % (res["stderr"] or res["stdout"]))
        cid = res["stdout"].strip().splitlines()[-1][:12]
        return cls(cid, name, "running")

    def _ref(self):
        return self.name or self.id

    def _ensure_running(self):
        st = self.status()
        if st == "running":
            return
        if st in ("paused", "stopped"):
            self.resume()
            return
        raise RuntimeError("docker container %s is %s" % (self._ref(), st))

    def status(self):
        res = self._cli(["inspect", "-f", "{{.State.Status}}", self._ref()], timeout=15)
        if res["exit"] != 0:
            raise RuntimeError("docker inspect failed: %s" % (res["stderr"] or res["stdout"]))
        st = res["stdout"].strip().lower()
        if st in ("running", "paused"):
            self._status = st
            return st
        if st in ("restarting", "created"):
            return "starting"
        self._status = "stopped"
        return "stopped"

    def run(self, argv, env=None, timeout=180):
        self._ensure_running()
        args = ["exec", "-w", BOX_ROOT]
        for k, v in (env or {}).items():
            args += ["-e", "%s=%s" % (k, v)]
        args.append(self._ref())
        args.extend(list(argv))
        return self._cli(args, timeout=timeout + 15)

    def put(self, files):
        self._ensure_running()
        tar_data = _tar_bytes(files)
        res = self._cli(
            ["exec", "-i", self._ref(), "sh", "-c", "mkdir -p %s && tar xz -C %s" % (BOX_ROOT, BOX_ROOT)],
            input_bytes=tar_data,
            timeout=120,
        )
        if res["exit"] != 0:
            raise RuntimeError("docker upload failed: %s" % (res["stderr"] or res["stdout"]))
        return res

    def get(self, paths):
        res = self.run(["sh", "-c", _posix_read_tar_cmd(BOX_ROOT, paths)], timeout=120)
        raw = "".join((res["stdout"] or "").split())
        if res["exit"] != 0:
            raise RuntimeError("docker read failed: %s" % (res["stderr"] or res["stdout"]))
        if not raw:
            return {}
        return _untar_blob(base64.b64decode(raw))

    def pause(self):
        self._ensure_running()
        slug = re.sub(r"[^a-z0-9_.-]+", "-", self.name.lower()).strip("-") or "vm"
        tag = "retaken-chk:%s-%d" % (slug[:40], int(time.time() * 1000))
        commit = self._cli(["commit", self._ref(), tag], timeout=120)
        if commit["exit"] != 0:
            raise RuntimeError("docker commit failed: %s" % (commit["stderr"] or commit["stdout"]))
        p = self._cli(["pause", self._ref()], timeout=30)
        if p["exit"] != 0:
            raise RuntimeError("docker pause failed: %s" % (p["stderr"] or p["stdout"]))
        self._status = "paused"
        return tag

    def resume(self):
        st = self.status()
        if st == "running":
            return self
        cmd = "unpause" if st == "paused" else "start"
        res = self._cli([cmd, self._ref()], timeout=30)
        if res["exit"] != 0:
            raise RuntimeError("docker %s failed: %s" % (cmd, res["stderr"] or res["stdout"]))
        self._status = "running"
        return self

    def fork(self, name, checkpoint=None):
        use_image = checkpoint
        if not use_image:
            use_image = self.pause()
            self.resume()
        self._cli(["rm", "-f", name], timeout=20)
        res = self._cli([
            "run", "-d", "--name", name, "--label", "retaken=1",
            "-w", BOX_ROOT, use_image,
            "sh", "-c", "mkdir -p %s && while true; do sleep 3600; done" % BOX_ROOT,
        ], timeout=120)
        if res["exit"] != 0:
            raise RuntimeError("docker fork failed: %s" % (res["stderr"] or res["stdout"]))
        cid = res["stdout"].strip().splitlines()[-1][:12]
        return DockerBox(cid, name, "running")

    def stop(self):
        st = self.status()
        if st == "paused":
            self._cli(["unpause", self._ref()], timeout=20)
        res = self._cli(["stop", "-t", "2", self._ref()], timeout=30)
        if res["exit"] != 0:
            raise RuntimeError("docker stop failed: %s" % (res["stderr"] or res["stdout"]))
        self._status = "stopped"

    def delete(self):
        res = self._cli(["rm", "-f", self._ref()], timeout=30)
        if res["exit"] != 0:
            msg = (res["stderr"] or res["stdout"]).lower()
            if "no such container" not in msg:
                raise RuntimeError("docker rm failed: %s" % (res["stderr"] or res["stdout"]))


class HttpVmBox(Box):
    """Standardized Retaken HTTP VM Adapter v1 (bring any remote VM API)."""

    kind = "http"

    def __init__(self, sandbox_id, name, status="running"):
        self.id = sandbox_id
        self.name = name
        self._status = status

    def _req(self, method, path, payload=None, timeout=120):
        cfg = http_vm_config()
        if not cfg["url"]:
            raise ValueError("HTTP VM Control URL is not set. Configure it in Keys (BYOK) or env.")
        url = "%s%s" % (cfg["url"], path)
        headers = {"User-Agent": "retaken/1.0"}
        if cfg["token"]:
            hdr_name = cfg.get("header") or "Authorization"
            val = cfg["token"]
            if hdr_name.lower() == "authorization" and not val.lower().startswith("bearer "):
                val = "Bearer %s" % val
            headers[hdr_name] = val
        data = None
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
            doc = json.loads(body) if body else {}
        except ValueError:
            doc = {"raw": body.decode(errors="replace")}
        if status >= 300:
            err = doc.get("error") or doc.get("raw") or body.decode(errors="replace")
            raise RuntimeError("http vm %s %s failed (%s): %s" % (method, path, status, err))
        return doc.get("data", doc) if isinstance(doc, dict) else doc

    @classmethod
    def list_sandboxes(cls, limit=50):
        data = cls(None, "list")._req("GET", "/v1/sandboxes?limit=%d" % limit, timeout=20)
        return data.get("sandboxes", []) if isinstance(data, dict) else []

    @classmethod
    def delete_id(cls, sandbox_id, name=""):
        cls(sandbox_id, name or sandbox_id).delete()

    @classmethod
    def create(cls, name, image=None):
        cfg = http_vm_config()
        data = cls(None, name)._req(
            "POST", "/v1/sandboxes", {"name": name, "image": image or cfg["image"]}, timeout=180
        )
        return cls(data.get("sandbox_id") or data.get("id") or name, data.get("name", name),
                   data.get("status", "running"))

    def _ensure_running(self):
        st = self.status()
        if st == "running":
            return
        if st == "paused":
            self.resume()
            return
        raise RuntimeError("HTTP VM sandbox %s is %s" % (self.name, st))

    def run(self, argv, env=None, timeout=180):
        self._ensure_running()
        data = self._req(
            "POST",
            "/v1/sandboxes/%s/exec" % self.id,
            {"argv": list(argv), "env": dict(env or {}), "timeout": timeout},
            timeout=timeout + 30,
        )
        return {
            "exit": int(data.get("exit", data.get("exitCode", 0))),
            "stdout": data.get("stdout", "") or "",
            "stderr": data.get("stderr", "") or "",
        }

    def put(self, files):
        self._ensure_running()
        encoded = {}
        for rel, content in files.items():
            blob = content if isinstance(content, bytes) else str(content).encode()
            encoded[rel.lstrip("/")] = base64.b64encode(blob).decode()
        return self._req("PUT", "/v1/sandboxes/%s/files" % self.id, {"files": encoded}, timeout=120)

    def get(self, paths):
        self._ensure_running()
        data = self._req(
            "POST",
            "/v1/sandboxes/%s/files/read" % self.id,
            {"paths": _normalize_rel_paths(paths)},
            timeout=120,
        )
        raw_files = (data.get("files") or {}) if isinstance(data, dict) else {}
        out = {}
        for rel, b64 in raw_files.items():
            out[rel] = base64.b64decode(b64) if isinstance(b64, str) else b""
        return out

    def pause(self):
        data = self._req("POST", "/v1/sandboxes/%s/pause" % self.id, {}, timeout=120)
        checkpoint = data.get("checkpoint") or ("chk-%d" % int(time.time()))
        self._status = "paused"
        return checkpoint

    def resume(self):
        self._req("POST", "/v1/sandboxes/%s/resume" % self.id, {}, timeout=120)
        self._status = "running"
        return self

    def fork(self, name, checkpoint=None):
        payload = {"name": name}
        if checkpoint:
            payload["checkpoint"] = checkpoint
        data = self._req("POST", "/v1/sandboxes/%s/fork" % self.id, payload, timeout=180)
        return HttpVmBox(
            data.get("sandbox_id") or data.get("id") or name,
            data.get("name", name),
            data.get("status", "running"),
        )

    def stop(self):
        self._req("POST", "/v1/sandboxes/%s/stop" % self.id, {}, timeout=120)
        self._status = "stopped"

    def delete(self):
        try:
            self._req("DELETE", "/v1/sandboxes/%s" % self.id, timeout=30)
        except RuntimeError as exc:
            if "(404)" in str(exc).lower() or "not found" in str(exc).lower():
                return
            raise

    def status(self):
        data = self._req("GET", "/v1/sandboxes/%s" % self.id, timeout=30)
        self._status = data.get("status", "unknown")
        return self._status


class LocalBox(Box):
    kind = "local"

    def __init__(self, name):
        self.name = name
        self.id = "local-%s" % name
        self.root = config.STATE_DIR / "local" / name
        self.root.mkdir(parents=True, exist_ok=True)

    def _power_file(self):
        return config.STATE_DIR / "local" / "_power" / ("%s.state" % self.name)

    def _set_power(self, state: str):
        pf = self._power_file()
        pf.parent.mkdir(parents=True, exist_ok=True)
        pf.write_text(state)

    def run(self, argv, env=None, timeout=180):
        if self.status() == "paused":
            self.resume()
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
        self._set_power("paused")
        return label

    def resume(self):
        self._set_power("running")
        return self

    def fork(self, name, checkpoint=None):
        child = LocalBox(name)
        source = self._snapshots() / checkpoint if checkpoint else self.root
        if child.root.exists():
            shutil.rmtree(child.root)
        shutil.copytree(source, child.root)
        child._set_power("running")
        return child

    def stop(self):
        self._set_power("stopped")
        return None

    def delete(self):
        if self.root.exists():
            shutil.rmtree(self.root)
        pf = self._power_file()
        pf.unlink(missing_ok=True)
        snap = self._snapshots()
        if snap.exists():
            shutil.rmtree(snap, ignore_errors=True)

    def status(self):
        try:
            st = self._power_file().read_text().strip()
            return st or "running"
        except OSError:
            return "running"


def box_for(kind: str, sandbox_id: str, name: str) -> Box:
    if kind == "local":
        return LocalBox(name)
    if kind == "docker":
        return DockerBox(sandbox_id or name, name)
    if kind == "http":
        return HttpVmBox(sandbox_id or name, name)
    return ArchilBox(sandbox_id, name)


def list_provider_sandboxes(kind: str, limit=50) -> list:
    if kind == "archil":
        return ArchilBox.list_sandboxes(limit=limit)
    if kind == "docker":
        return DockerBox.list_sandboxes(limit=limit)
    if kind == "http":
        return HttpVmBox.list_sandboxes(limit=limit)
    return []


def delete_provider_sandbox(kind: str, sandbox_id: str, name: str = ""):
    if kind == "archil":
        ArchilBox.delete_id(sandbox_id, name)
    elif kind == "docker":
        DockerBox.delete_id(sandbox_id, name)
    elif kind == "http":
        HttpVmBox.delete_id(sandbox_id, name)


def open_box(name, kind):
    if kind == "local":
        return LocalBox(name)
    if kind in ("docker", "http"):
        return box_for(kind, name, name)
    box = ArchilBox(None, name)
    data = box._req("GET", "/api/sandboxes/%s" % name)
    box.id = data["sandbox_id"]
    box._status = data.get("status", "running")
    return box
