"""Run a Tulpa program against a MuJoCo model (headless CLI, also used by the IDE).

    python -m tulpa_bridge run workspace/kestrel/main.rav --model models/kestrel.xml
    python -m tulpa_bridge run prog.rav --model m.xml --realtime 1 --timeout 120
    python -m tulpa_bridge exec prog.rav            # plain run, no simulator
    python -m tulpa_bridge serve --model m.xml --host 0.0.0.0 --port 7000 \
        --tls-cert server.pem --tls-key server.key [--client-ca clients.pem]
                                                    # co-simulator for remote programs (TLS 1.3)
    (arguments after `--` are passed to the program as ARGS)
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from tulpa_bridge import telemetry, toolchain

logger = logging.getLogger(__name__)


class TulpaProcess:
    """Spawns ``tulpa`` and streams stdout/stderr line by line to callbacks."""

    def __init__(self, tc: toolchain.Toolchain, args: list[str], cwd: str,
                 env: Optional[dict] = None,
                 on_stdout: Optional[Callable[[str], None]] = None,
                 on_stderr: Optional[Callable[[str], None]] = None,
                 on_telemetry: Optional[Callable[[dict], None]] = None,
                 program: Optional[str] = None) -> None:
        # `program` runs another executable (e.g. one `tulpa build --exe` produced) with the
        # toolchain's environment; by default the process is `tulpa` itself.
        self.tc, self.args, self.cwd, self.program = tc, args, cwd, program
        self.env = tc.env({"TULPA_TELEMETRY": "1", **(env or {})})
        self.on_stdout = on_stdout or (lambda s: print(s, flush=True))
        self.on_stderr = on_stderr or (lambda s: print(s, file=sys.stderr, flush=True))
        self.on_telemetry = on_telemetry
        self.proc: Optional[subprocess.Popen] = None
        self._pumps: list[threading.Thread] = []

    def start(self) -> "TulpaProcess":
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        cmd = [self.program, *self.args] if self.program else self.tc.cmd(*self.args)
        self.proc = subprocess.Popen(cmd, cwd=self.cwd, env=self.env,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", errors="replace", bufsize=1,
                                     creationflags=flags)
        self._pumps = [threading.Thread(target=self._pump, args=(self.proc.stdout, True), daemon=True),
                       threading.Thread(target=self._pump, args=(self.proc.stderr, False), daemon=True)]
        for t in self._pumps:
            t.start()
        return self

    def _pump(self, stream, is_out: bool) -> None:
        for line in iter(stream.readline, ""):
            line = line.rstrip("\n")
            if is_out:
                rec = telemetry.parse(line)
                if rec is not None:
                    if self.on_telemetry:
                        self.on_telemetry(rec)
                    continue
                self.on_stdout(line)
            else:
                self.on_stderr(line)
        stream.close()

    def wait(self, timeout: Optional[float] = None) -> int:
        """Waits for the process *and* for its output to be delivered. Returning while the pump
        threads still print truncated the output and could crash the interpreter at shutdown
        ("could not acquire lock for <stdout> at interpreter shutdown")."""
        assert self.proc is not None
        rc = self.proc.wait(timeout)
        for t in self._pumps:
            t.join(timeout=10)
        return rc

    def kill(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.kill()


def run_cosim(script: str, model: str, realtime: float = 0.0, timeout: Optional[float] = None,
              tc: Optional[toolchain.Toolchain] = None, script_args: Optional[list[str]] = None,
              on_telemetry: Optional[Callable[[dict], None]] = None, quiet: bool = False) -> int:
    from physics_engine.engine import PhysicsEngine
    from tulpa_bridge.cosim_server import CoSimServer, CoSimSession

    tc = tc or toolchain.find()
    if tc is None:
        print("error: tulpa toolchain not found (set TULPA_BIN or install tulpa)", file=sys.stderr)
        return 2
    engine = PhysicsEngine()
    engine.load_model_from_path(model)
    session = CoSimSession(engine, realtime=realtime)
    if not quiet:
        session.on_notify = lambda m, p: print(f"[sim:{m}] {p}", file=sys.stderr)
    server = CoSimServer(session).start()
    script_path = Path(script).resolve()
    proc = TulpaProcess(tc, [str(script_path), *(script_args or [])], cwd=str(toolchain.project_root(script_path)),
                        env={"TULPA_COSIM": server.address, "RAVIDE_MODEL": str(Path(model).resolve()),
                             "HERMISIM_MODEL": str(Path(model).resolve())},
                        on_telemetry=on_telemetry,
                        on_stdout=(lambda s: None) if quiet else None).start()
    t0 = time.time()
    try:
        code = proc.wait(timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        print(f"error: timed out after {timeout}s", file=sys.stderr)
        code = 124
    finally:
        server.stop()
    if not quiet:
        print(f"[ravide] exit {code} — {session.steps} physics steps, sim t={engine.simulation_time:.3f}s, "
              f"wall {time.time() - t0:.2f}s", file=sys.stderr)
    return code


_SELFTEST_MODEL = """<mujoco><option timestep="0.002"/><worldbody><light pos="0 0 3"/>
<geom type="plane" size="2 2 .1"/><body name="bob" pos="0 0 1"><joint name="hinge" type="hinge" axis="0 1 0"/>
<geom type="capsule" fromto="0 0 0 0 0 -.5" size=".04"/></body></worldbody>
<actuator><motor joint="hinge" name="m"/></actuator></mujoco>"""

_SELFTEST_RAV = """let sim = cosim::connect()
let info = sim.info()
let o = sim.reset()
for i in 0..20 { o = sim.step([0.1], 5) }
print("COSIM-OK", info.nu, o.time)
"""


def selftest_cosim(tc: Optional[toolchain.Toolchain] = None, timeout: float = 30.0) -> tuple[bool, str]:
    """End-to-end check: start a co-sim server on a pendulum, run a Tulpa client that steps it."""
    import tempfile
    from physics_engine.engine import PhysicsEngine
    from tulpa_bridge.cosim_server import CoSimServer, CoSimSession

    tc = tc or toolchain.find()
    if tc is None:
        return False, "tulpa toolchain not found (Settings ▸ Tulpa Toolchain, or set TULPA_BIN)"
    with tempfile.TemporaryDirectory(prefix="ravide-selftest-") as tmp:
        model = Path(tmp) / "pendulum.xml"
        model.write_text(_SELFTEST_MODEL)
        script = Path(tmp) / "selftest.rav"
        script.write_text(_SELFTEST_RAV)
        engine = PhysicsEngine()
        engine.load_model_from_path(str(model))
        session = CoSimSession(engine)
        try:
            server = CoSimServer(session).start()
        except OSError as exc:
            return False, f"cannot open the co-sim TCP port on 127.0.0.1: {exc} (firewall/endpoint security?)"
        out: list[str] = []
        err: list[str] = []
        proc = TulpaProcess(tc, [str(script)], cwd=tmp, env={"TULPA_COSIM": server.address},
                            on_stdout=out.append, on_stderr=err.append).start()
        try:
            code = proc.wait(timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = 124
        finally:
            server.stop()
        time.sleep(0.05)
        text = "".join(out) + "".join(err)
        if code == 0 and "COSIM-OK" in text:
            return True, f"tulpa ↔ {server.address}: {session.steps} physics steps, sim t={engine.simulation_time:.3f}s"
        why = "timed out" if code == 124 else f"exit {code}"
        return False, f"{why}: {text.strip()[-800:] or '(no output)'}"


def serve_cosim(model: str, host: str, port: int, realtime: float = 0.0,
                tls_cert: Optional[str] = None, tls_key: Optional[str] = None,
                client_ca: Optional[str] = None, quiet: bool = False,
                ready: Optional[Callable[[str], None]] = None,
                stop: Optional[threading.Event] = None) -> int:
    """Hosts a co-simulator for programs on other machines. Beyond loopback it needs TLS."""
    from physics_engine.engine import PhysicsEngine
    from tulpa_bridge.cosim_server import CoSimServer, CoSimSession, tls_context

    if bool(tls_cert) != bool(tls_key):
        print("error: give both --tls-cert and --tls-key", file=sys.stderr)
        return 2
    if client_ca and not tls_cert:
        print("error: --client-ca needs --tls-cert and --tls-key", file=sys.stderr)
        return 2
    engine = PhysicsEngine()
    engine.load_model_from_path(model)
    session = CoSimSession(engine, realtime=realtime)
    if not quiet:
        session.on_notify = lambda m, p: print(f"[sim:{m}] {p}", file=sys.stderr)
    try:
        tls = tls_context(tls_cert, tls_key, client_ca) if tls_cert else None
        server = CoSimServer(session, host=host, port=port, tls=tls).start()
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"[ravide] co-simulating {Path(model).name} on {server.address}"
          f"{' (mutual TLS)' if client_ca else ''}", file=sys.stderr, flush=True)
    if ready:
        ready(server.address)
    stop = stop or threading.Event()
    try:
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="ravide", description=".RAV IDE × Tulpa runner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run a Tulpa program in lock-step with a MuJoCo model")
    r.add_argument("script")
    r.add_argument("--model", required=True)
    r.add_argument("--realtime", type=float, default=0.0, help="0 = as fast as possible, 1 = real time")
    r.add_argument("--timeout", type=float, default=None)
    r.add_argument("--quiet", action="store_true")
    e = sub.add_parser("exec", help="run a Tulpa program without a simulator")
    e.add_argument("script")
    sv = sub.add_parser("serve", help="host a co-simulator for Tulpa programs on other machines")
    sv.add_argument("--model", required=True)
    sv.add_argument("--host", default="127.0.0.1", help="address to bind; beyond loopback needs TLS")
    sv.add_argument("--port", type=int, default=7000)
    sv.add_argument("--realtime", type=float, default=0.0)
    sv.add_argument("--tls-cert", help="PEM certificate chain (enables TLS 1.3)")
    sv.add_argument("--tls-key", help="PEM private key")
    sv.add_argument("--client-ca", help="PEM CA bundle; clients must present a certificate it signed")
    sv.add_argument("--quiet", action="store_true")
    sub.add_parser("doctor", help="show toolchain status")
    a, extra = ap.parse_known_args(argv)
    a.args = [x for x in extra if x != "--"]
    logging.basicConfig(level=logging.WARNING)
    if a.cmd == "doctor":
        tc = toolchain.find()
        print(f"tulpa:   {tc.binary if tc else 'NOT FOUND'}\nversion: {tc.version if tc else '-'}\n"
              f"stdlib:  {tc.stdlib if tc else '-'}")
        try:
            import mujoco
            print(f"mujoco:  {mujoco.__version__}")
        except ImportError:
            print("mujoco:  NOT INSTALLED")
        from physics_engine import gl_backend
        rc = 0 if tc else 1
        if tc:
            ok, detail = selftest_cosim(tc)
            print(f"cosim:   {'ok' if ok else 'FAILED'} ({detail.strip()})")
            rc = rc or (0 if ok else 4)
        ok, detail = gl_backend.probe()
        print(f"render:  {'ok' if ok else 'FAILED'} ({detail.strip()})")
        if not ok and ("--render" in a.args or "--render" in (argv or sys.argv)):
            rc = rc or 3          # rendering is only fatal when asked for (CI runners have no GPU)
        return rc
    if a.cmd == "serve":
        return serve_cosim(a.model, a.host, a.port, a.realtime, a.tls_cert, a.tls_key, a.client_ca, a.quiet)
    if a.cmd == "exec":
        tc = toolchain.find()
        if tc is None:
            print("error: tulpa toolchain not found", file=sys.stderr)
            return 2
        p = Path(a.script).resolve()
        return TulpaProcess(tc, [str(p), *a.args], cwd=str(toolchain.project_root(p))).start().wait()
    return run_cosim(a.script, a.model, a.realtime, a.timeout, script_args=a.args, quiet=a.quiet)


if __name__ == "__main__":
    sys.exit(main())
