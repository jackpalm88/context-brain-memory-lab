"""Disposable PostgreSQL database + the real Memory Lab API on loopback ports."""
from __future__ import annotations

import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[2]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Environment:
    """Context manager. Either starts its own cluster from --pg-bin, or creates and
    drops one database on the server given by --admin-dsn."""

    def __init__(self, workdir: Path, pg_bin: Path | None, admin_dsn: str | None):
        self.workdir, self.pg_bin, self.admin_dsn = workdir, pg_bin, admin_dsn
        self.database = f"reauth_experiment_{uuid.uuid4().hex[:12]}"
        self.server = None
        self.cluster = None
        self.created_db = False
        self.deviations: list[str] = []
        path = os.environ.get("PATH", "/usr/bin:/bin")
        # A clean environment: no provider key or user setting can reach the server.
        self.env = {"PATH": f"{pg_bin}:{path}" if pg_bin else path, "HOME": str(workdir), "LC_ALL": "C.UTF-8"}

    def psql(self, dsn: str, *args: str, stdin: str | None = None) -> str:
        result = subprocess.run(["psql", dsn, "-X", "-q", "-tA", "-v", "ON_ERROR_STOP=1", *args],
                                input=stdin, text=True, capture_output=True, env=self.env)
        if result.returncode:
            raise RuntimeError(f"psql failed: {result.stderr[-2000:]}")
        return result.stdout.strip()

    def __enter__(self) -> "Environment":
        try:
            self._start()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def _start(self) -> None:
        if not shutil.which("psql", path=self.env["PATH"]):
            raise SystemExit("psql is required (use --pg-bin or put it on PATH)")
        if self.pg_bin:
            password, port = secrets.token_hex(16), free_port()
            self.cluster = self.workdir / "pgdata"
            pwfile = self.workdir / "pgpass"
            pwfile.write_text(password)
            subprocess.run([self.pg_bin / "initdb", "-D", self.cluster, "-U", "postgres", "-E", "UTF8",
                            "--locale=C.UTF-8", "--auth=scram-sha-256", f"--pwfile={pwfile}"],
                           check=True, stdout=subprocess.DEVNULL, env=self.env)
            pwfile.unlink()
            subprocess.run([self.pg_bin / "pg_ctl", "-D", self.cluster, "-w", "-l", self.workdir / "postgres.log",
                            "-o", f"-c listen_addresses=127.0.0.1 -c port={port} -c unix_socket_directories=''",
                            "start"], check=True, stdout=subprocess.DEVNULL, env=self.env)
            self.admin_dsn = f"postgresql://postgres:{password}@127.0.0.1:{port}/postgres"
        self.psql(self.admin_dsn, "-c", f'CREATE DATABASE "{self.database}"')
        self.created_db = True
        self.dsn = urlsplit(self.admin_dsn)._replace(path=f"/{self.database}").geturl()
        self.postgres_version = self.psql(self.dsn, "-c", "SHOW server_version")
        self._migrate()

        port = free_port()
        self.base_url = f"http://127.0.0.1:{port}"
        self.log = open(self.workdir / "memory_lab.log", "w")
        self.server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "memory_lab.api.main:app", "--host", "127.0.0.1", "--port", str(port),
             "--log-level", "warning"], cwd=REPO, stdout=self.log, stderr=self.log,
            env={**self.env, "DATABASE_URL": self.dsn, "MEMORY_LAB_AUTH_MODE": "api_key",
                 "LLM_PROVIDER": "none", "EMBEDDING_PROVIDER": "none", "PYTHONDONTWRITEBYTECODE": "1"})
        for _ in range(120):
            if self.server.poll() is not None:
                raise RuntimeError("Memory Lab exited: " + (self.workdir / "memory_lab.log").read_text()[-2000:])
            try:
                urllib.request.urlopen(self.base_url + "/health", timeout=2).close()
                return
            except OSError:
                time.sleep(0.5)
        raise RuntimeError("Memory Lab did not become healthy")

    def _migrate(self) -> None:
        has_pgcrypto = self.psql(self.dsn, "-c", "SELECT count(*) FROM pg_available_extensions WHERE name='pgcrypto'")
        for path in sorted((REPO / "migrations").glob("*.sql")):
            sql = path.read_text()
            if has_pgcrypto == "0" and "CREATE EXTENSION IF NOT EXISTS pgcrypto;" in sql:
                sql = sql.replace("CREATE EXTENSION IF NOT EXISTS pgcrypto;", "")
                self.deviations.append(
                    f"{path.name}: the pgcrypto extension line was skipped at apply time because this PostgreSQL "
                    "build does not ship it (gen_random_uuid() is built in since PostgreSQL 13)")
            self.psql(self.dsn, "-f", "-", stdin=sql)

    def workspace(self) -> str:
        """A fresh workspace per scenario keeps scenarios isolated."""
        slug = f"exp-{uuid.uuid4().hex[:12]}"
        return self.psql(self.dsn, "-c", f"INSERT INTO cb_workspaces (slug, title) VALUES ('{slug}', 'Synthetic experiment') "
                                         "RETURNING workspace_id")

    def api_key(self, workspace_id: str, role: str) -> str:
        """Uses the repository's own key script; only the hash is stored."""
        out = subprocess.run(["bash", str(REPO / "scripts" / "create_api_key.sh"), "--dsn", self.dsn, "--role", role,
                              "--workspace", workspace_id, "--name", f"experiment-{role}"],
                             check=True, text=True, capture_output=True, env=self.env).stdout
        return re.search(r"\bcbml_[0-9a-f]{40}\b", out).group(0)

    def __exit__(self, *_exc) -> None:
        if self.server:
            self.server.terminate()
            try:
                self.server.wait(20)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait()
            self.log.close()
        if self.created_db and not self.cluster:
            self.psql(self.admin_dsn, "-c", f'DROP DATABASE IF EXISTS "{self.database}" WITH (FORCE)')
        if self.cluster and (self.cluster / "postmaster.pid").exists():
            subprocess.run([self.pg_bin / "pg_ctl", "-D", self.cluster, "-m", "immediate", "-w", "stop"],
                           check=False, stdout=subprocess.DEVNULL, env=self.env)
