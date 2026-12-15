import logging
import os
from contextlib import asynccontextmanager
from secrets import compare_digest
from time import monotonic
from typing import Annotated

import docker
from docker.errors import DockerException
from docker.types import LogConfig
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, generate_latest
from pydantic import BaseModel, Field
from requests.exceptions import RequestException, Timeout

LOGGER = logging.getLogger(__name__)
SANDBOX_IMAGE = "python:3.11-slim"
TIMEOUT_SECONDS = 10


class RunRequest(BaseModel):
    code: str = Field(min_length=1, max_length=8000)


class RunResult(BaseModel):
    exit_code: int
    timed_out: bool
    stdout: str
    stderr: str
    oom_killed: bool
    runtime: str
    seconds: float


def runtime_for(engine_info: dict) -> str:
    return "runsc" if "runsc" in engine_info.get("Runtimes", {}) else "runc"


def run_in_container(client: docker.DockerClient, code: str) -> RunResult:
    started = monotonic()
    runtime = runtime_for(client.info())
    container = client.containers.create(
        image=SANDBOX_IMAGE,
        command=["python", "-I", "-c", code],
        runtime=runtime,
        network_mode="none",
        read_only=True,
        cap_drop=["ALL"],
        security_opt=["no-new-privileges"],
        user="65534:65534",
        mem_limit="128m",
        memswap_limit="128m",
        nano_cpus=500_000_000,
        pids_limit=32,
        tmpfs={"/tmp": "rw,noexec,nosuid,nodev,size=16m"},
        log_config=LogConfig(type=LogConfig.types.JSON, config={"max-size": "64k", "max-file": "1"}),
    )
    try:
        container.start()
        timed_out = False
        try:
            status = container.wait(timeout=TIMEOUT_SECONDS)
        except Timeout:
            timed_out = True
            container.reload()
            if container.attrs["State"]["Running"]:
                container.kill()
            status = container.wait(timeout=5)
        container.reload()
        return RunResult(
            exit_code=status["StatusCode"],
            timed_out=timed_out,
            stdout=container.logs(stdout=True, stderr=False)[:4000].decode("utf-8", "replace"),
            stderr=container.logs(stdout=False, stderr=True)[:2000].decode("utf-8", "replace"),
            oom_killed=container.attrs["State"]["OOMKilled"],
            runtime=container.attrs["HostConfig"]["Runtime"],
            seconds=monotonic() - started,
        )
    finally:
        container.remove(force=True)


def create_app() -> FastAPI:
    token = os.environ.get("SANDBOX_TOKEN")
    if not token:
        raise RuntimeError("Missing environment variable: SANDBOX_TOKEN")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        client = docker.from_env(timeout=15)
        app.state.docker = client
        try:
            yield
        finally:
            client.close()

    app = FastAPI(title="Day 28 Sandbox Runner", lifespan=lifespan)
    bearer = HTTPBearer(auto_error=False)
    registry = CollectorRegistry()
    runs = Counter(
        "day28_sandbox_runs_total",
        "Sandbox runs by outcome.",
        ["outcome"],
        registry=registry,
    )

    def authorize(
        credentials: Annotated[
            HTTPAuthorizationCredentials | None, Depends(bearer)
        ],
    ) -> None:
        if credentials is None or not compare_digest(
            credentials.credentials.encode("utf-8"), token.encode("utf-8")
        ):
            raise HTTPException(status_code=401, headers={"WWW-Authenticate": "Bearer"})

    @app.get("/health")
    def health() -> dict[str, str]:
        try:
            app.state.docker.ping()
        except (DockerException, RequestException):
            raise HTTPException(status_code=503, detail="Docker chưa sẵn sàng") from None
        return {"status": "ok"}

    @app.get("/probe", dependencies=[Depends(authorize)])
    def probe() -> dict[str, str]:
        try:
            info = app.state.docker.info()
        except (DockerException, RequestException):
            raise HTTPException(status_code=503, detail="Không đọc được thông tin Docker") from None
        return {"kernel": info["KernelVersion"], "runtime": runtime_for(info)}

    @app.get("/metrics", dependencies=[Depends(authorize)])
    def metrics() -> Response:
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    @app.post("/run", dependencies=[Depends(authorize)])
    def run(body: RunRequest) -> RunResult:
        try:
            result = run_in_container(app.state.docker, body.code)
        except (DockerException, RequestException):
            LOGGER.error("Docker failed to run or remove the sandbox container")
            runs.labels(outcome="error").inc()
            raise HTTPException(status_code=503, detail="Docker không chạy được sandbox") from None

        if result.timed_out:
            outcome = "timeout"
        elif result.exit_code != 0 or result.oom_killed:
            outcome = "error"
        else:
            outcome = "ok"
        runs.labels(outcome=outcome).inc()
        return result

    return app
