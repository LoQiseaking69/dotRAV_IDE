"""The Tulpa package registry, through the toolchain's own ``tulpa pkg`` commands.

Everything the Packages view does goes through ``tulpa pkg … --json`` so the IDE never edits
``tulpa.json`` or ``tulpa.lock`` itself and never talks to a registry on its own: installs,
pins, publishing, signatures, the offline cache and the security checks are exactly the ones
the CLI uses. This module has no Qt so it can be tested on its own.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from tulpa_bridge import toolchain

SORTS = ("downloads", "recent", "new", "name", "rating")
KINDS = ("library", "robotics", "sim-backend", "language-extension", "ide-plugin", "std-extension",
         "runtime-integration", "tool")
# commands this module needs that older toolchains don't have
REQUIRED = ("outdated", "author", "whoami", "pin", "resolve")
# paid packages need these too; older toolchains still browse and install free packages
COMMERCE = ("buy", "entitlements", "seller", "bundle")
MAX_PACKAGE_PRICE = 3.00    # USD, per package
MAX_BUNDLE_PRICE = 10.00    # USD, per library bundle
# HermiTech's fee on a sale, by the seller's sales over the last 90 days (see the Sell panel)
FEE_TIERS = ((1_000, 15), (10_000, 10), (None, 5))


def price_label(cents: Any) -> str:
    """'$2.50' for 250; '' for free (None/0/garbage)."""
    try:
        c = int(cents)
    except (TypeError, ValueError):
        return ""
    return f"${c // 100:,}.{c % 100:02d}" if c > 0 else ""


def check_price(text: str, bundle: bool = False) -> Optional[str]:
    """None if ``text`` is a valid price (or blank = free), else why not. Mirrors the registry's rule."""
    t = (text or "").strip().lstrip("$")
    if not t or t in ("0", "0.0", "0.00"):
        return None if not bundle else "a bundle needs a price"
    top = MAX_BUNDLE_PRICE if bundle else MAX_PACKAGE_PRICE
    if not re.fullmatch(r"\d{0,6}(\.\d{1,2})?", t) or t == ".":
        return f"'{text}' isn't a USD amount like 2.50"
    v = float(t)
    if v < 0.5 or v > top:
        return f"price must be between $0.50 and ${top:.2f}"
    return None


class PackageError(Exception):
    """A ``tulpa pkg`` command failed. ``str(e)`` is the toolchain's message, cleaned up."""

    def __init__(self, message: str, *, offline: bool = False, output: str = "") -> None:
        super().__init__(message)
        self.offline = offline
        self.output = output


@dataclass
class Result:
    data: Any
    offline: bool = False          # answered from the local registry cache
    notes: list[str] = field(default_factory=list)


def _clean_error(text: str) -> str:
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    lines = [ln[len("error: "):] if ln.lower().startswith("error: ") else ln for ln in lines]
    lines = [ln[len("tulpa: "):] if ln.startswith("tulpa: ") else ln for ln in lines]
    return "\n".join(lines) or "the command failed"


def _json_payload(text: str) -> Any:
    """The JSON document in ``text`` (stdout may carry progress lines around it)."""
    text = text.strip()
    if not text:
        raise ValueError("no output")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        raise ValueError("no JSON in output")
    s = min(starts)
    e = max(text.rfind("}"), text.rfind("]"))
    return json.loads(text[s:e + 1])


class PackageClient:
    """One project's view of the registry. ``project`` may be None for browsing only."""

    def __init__(self, tc: Optional[toolchain.Toolchain], project: Optional[str] = None,
                 registry: Optional[str] = None, timeout: float = 120) -> None:
        self.tc = tc
        self.project = project
        self.registry = registry or None
        self.timeout = timeout
        self._supported: Optional[bool] = None
        self._help: str = ""

    # ------------------------------------------------------------------ plumbing
    def available(self) -> Optional[str]:
        """None if usable, else why not (shown in the view instead of a broken list)."""
        if self.tc is None:
            return "The Tulpa toolchain wasn't found. Set it under Settings ▸ Tulpa Toolchain."
        if self._supported is None:
            try:
                r = self.tc.run("pkg", "help", timeout=20)
                text = self._help = (r.stdout or "") + (r.stderr or "")
                self._supported = all(f"  {c}" in text for c in REQUIRED)
            except (OSError, subprocess.SubprocessError):
                self._supported = False
        if not self._supported:
            return (f"This Tulpa toolchain ({self.tc.version}) is too old for the Packages view: it needs "
                    "`tulpa pkg outdated`, `author`, `pin` and `resolve`. Update Tulpa and restart.")
        return None

    def _env(self, offline: bool = False) -> dict:
        extra: dict = {}
        if self.registry:
            extra["TULPA_REGISTRY"] = self.registry
        if offline:
            extra["TULPA_OFFLINE"] = "1"
        return extra

    def _cwd(self, cwd: Optional[str]) -> str:
        if cwd:
            return cwd
        if self.project and (Path(self.project) / "tulpa.json").is_file():
            return self.project
        return self.project or str(Path.home())

    def run(self, *args: str, cwd: Optional[str] = None, json_out: bool = True, offline: bool = False,
            timeout: Optional[float] = None) -> Result:
        if self.tc is None:
            raise PackageError("The Tulpa toolchain wasn't found.")
        argv = ["pkg", *args] + (["--json"] if json_out else [])
        try:
            r = self.tc.run(*argv, cwd=self._cwd(cwd), timeout=timeout or self.timeout,
                            extra_env=self._env(offline))
        except subprocess.TimeoutExpired:
            raise PackageError(f"`tulpa {' '.join(argv)}` timed out (is the registry reachable?)")
        except OSError as e:
            raise PackageError(f"couldn't run tulpa: {e}")
        stderr = r.stderr or ""
        notes = [ln.strip() for ln in stderr.splitlines() if ln.strip().startswith(("offline:", "warning:"))]
        was_offline = any(n.startswith("offline:") for n in notes)
        if r.returncode != 0:
            msg = _clean_error(stderr or r.stdout)
            raise PackageError(msg, offline=was_offline or "unreachable" in msg,
                               output=(r.stdout or "") + stderr)
        if not json_out:
            return Result(r.stdout, was_offline, notes)
        try:
            data = _json_payload(r.stdout)
        except ValueError:
            raise PackageError(f"unexpected output from `tulpa {' '.join(argv)}`:\n{r.stdout[:400]}")
        if isinstance(data, dict) and data.pop("_offline", False):
            was_offline = True
        return Result(data, was_offline, notes)

    # ------------------------------------------------------------------ discovery
    def search(self, query: str = "", *, sort: str = "downloads", kind: str = "", author: str = "",
               tag: str = "", category: str = "", offline: bool = False) -> Result:
        args = ["search", *query.split()]
        if sort and sort != "downloads":
            if sort not in SORTS:
                raise PackageError(f"unknown sort '{sort}'")
            args += ["--sort", sort]
        for flag, v in (("--kind", kind), ("--author", author), ("--tag", tag), ("--category", category)):
            if v:
                args += [flag, v]
        return self.run(*args, offline=offline)

    def info(self, name: str, offline: bool = False) -> Result:
        return self.run("info", name, offline=offline)

    def docs(self, name: str, version: Optional[str] = None, offline: bool = False) -> Result:
        return self.run("docs", name, *([version] if version else []), offline=offline)

    def author(self, ident: str, offline: bool = False) -> Result:
        return self.run("author", ident, offline=offline)

    def whoami(self) -> Result:
        return self.run("whoami")

    # ------------------------------------------------------------------ project
    def has_project(self) -> bool:
        return bool(self.project) and (Path(self.project) / "tulpa.json").is_file()

    def manifest(self) -> dict:
        """Read-only look at tulpa.json (direct dependencies and their requirements)."""
        if not self.has_project():
            return {}
        try:
            return json.loads((Path(self.project) / "tulpa.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def outdated(self, offline: bool = False) -> Result:
        return self.run("outdated", offline=offline)

    def resolve(self) -> Result:
        return self.run("resolve")

    def init(self, name: Optional[str] = None) -> Result:
        return self.run("init", *([name] if name else []), json_out=False)

    def add(self, name: str, req: Optional[str] = None) -> Result:
        return self.run("add", f"{name}@{req}" if req else name, json_out=False)

    def remove(self, name: str) -> Result:
        return self.run("remove", name, json_out=False)

    def update(self, name: Optional[str] = None) -> Result:
        return self.run("update", *([name] if name else []), json_out=False)

    def pin(self, name: str, version: Optional[str] = None) -> Result:
        return self.run("pin", name, *([version] if version else []), json_out=False)

    def unpin(self, name: str) -> Result:
        return self.run("unpin", name, json_out=False)

    def install(self, offline: bool = False) -> Result:
        return self.run("install", *(["--offline"] if offline else []), json_out=False)

    # ------------------------------------------------------------------ publishing
    def set_profile(self, **fields: str) -> Result:
        args = ["profile"] + [f"--{k}={v}" for k, v in fields.items() if v]
        return self.run(*args, json_out=False)

    def publish_preview(self, package_dir: str, run_tests: bool = True) -> Result:
        """The listing as the registry will show it, plus problems/warnings. Never uploads.

        A package that isn't ready makes the command fail, but it still prints the listing, so
        that case is returned as data (``listing["problems"]`` non-empty), not raised.
        """
        args = ["publish", "--preview"] + ([] if run_tests else ["--no-tests"])
        try:
            return self.run(*args, cwd=package_dir, timeout=max(self.timeout, 600))
        except PackageError as e:
            try:
                data = _json_payload(e.output)
            except ValueError:
                raise e
            if isinstance(data, dict) and "problems" in data:
                return Result(data, e.offline)
            raise

    # ------------------------------------------------------------------ paid packages
    def sells(self) -> bool:
        """True if this toolchain can buy and sell paid packages."""
        if self.available() is not None:
            return False
        return all(f"  {c}" in self._help for c in COMMERCE)

    def buy(self, name: str, bundle: bool = False) -> Result:
        """Starts HermiTech checkout. ``data``: {url, session, price_cents, owned}."""
        return self.run("buy", name, *(["--bundle"] if bundle else []))

    def claim(self, name: str, session: str, bundle: bool = False) -> Result:
        """After paying: collects the entitlement. ``data``: {paid: bool, entitlement?}."""
        return self.run("buy", name, *(["--bundle"] if bundle else []), "--claim", session)

    def entitlements(self, restore: bool = False) -> Result:
        """``data``: {entitlements: [...], restored: n}."""
        return self.run("entitlements", *(["--restore"] if restore else []))

    def owns(self, name: str) -> bool:
        """Whether this key holds an entitlement covering ``name``. Raises PackageError when the
        entitlements can't be read, so a failed check is never mistaken for "not owned"."""
        ents = (self.entitlements().data or {}).get("entitlements") or []
        return any(name in (e.get("packages") or []) for e in ents)

    def seller_status(self) -> Result:
        """``data``: {eligible, plan, account, payouts_enabled, fee_percent, trailing_90d_cents, next_tier, cert, reason}."""
        return self.run("seller", "status")

    def seller_link(self) -> str:
        """The HermiTech page that links this publisher key to a selling plan and Stripe payouts."""
        return str((self.run("seller", "link").data or {}).get("url") or "")

    def bundle_info(self, name: str) -> Result:
        return self.run("bundle", "info", name)

    def bundle_publish(self, name: str, packages_: list[str], price: str, title: str = "",
                       description: str = "") -> Result:
        why = check_price(price, bundle=True)
        if why:
            raise PackageError(why)
        args = ["bundle", "publish", name, *packages_, "--price", price.strip().lstrip("$")]
        if title:
            args += ["--title", title]
        if description:
            args += ["--description", description]
        return self.run(*args, json_out=False)

    def bundle_remove(self, name: str) -> Result:
        return self.run("bundle", "remove", name, json_out=False)

    def publish(self, package_dir: str, run_tests: bool = True) -> Result:
        """Uploads. Only call after the user confirmed the preview; passes --yes for that reason."""
        args = ["publish", "--yes"] + ([] if run_tests else ["--no-tests"])
        return self.run(*args, cwd=package_dir, json_out=False, timeout=max(self.timeout, 600))


def installed_rows(outdated: list[dict], manifest: dict, resolve: Optional[dict] = None) -> list[dict]:
    """Rows for the Installed list: one per locked package, direct dependencies first."""
    direct = set((manifest.get("dependencies") or {}).keys())
    rows = []
    for r in outdated or []:
        cur, wanted, latest = r.get("current"), r.get("wanted"), r.get("latest")
        rows.append({
            **r,
            "direct": r.get("name") in direct or bool(r.get("direct")),
            "update": bool(wanted and cur and wanted != cur),
            "major": bool(latest and wanted and latest != wanted),
        })
    rows.sort(key=lambda r: (not r["direct"], r.get("name") or ""))
    return rows


def conflict_text(resolve: Optional[dict]) -> Optional[str]:
    if resolve and resolve.get("ok") is False:
        return str(resolve.get("error") or "the dependencies don't resolve")
    return None


def fee_text(status: dict) -> str:
    """A seller's current fee and the next step down, for the Sell panel."""
    pct = status.get("fee_percent")
    if pct is None:
        return ("HermiTech fee: 15% of your sales over the last 90 days under $1,000, 10% up to $10,000, 5% above; "
                "card processing (2.9% + 30¢) is passed through.")
    sales = price_label(status.get("trailing_90d_cents")) or "$0.00"
    nxt = status.get("next_tier") or {}
    tail = (f"; drops to {nxt.get('fee_percent')}% at {price_label(nxt.get('at_cents'))}"
            if nxt.get("at_cents") else "; the lowest tier")
    return f"HermiTech fee: {pct}% (your last 90 days: {sales}){tail}; card processing (2.9% + 30¢) is passed through."


def human_count(n: Any) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "0"
    for unit, div in (("M", 1_000_000), ("k", 1_000)):
        if n >= div:
            v = n / div
            return f"{v:.1f}{unit}".replace(".0", "")
    return str(n)


def default_registry_label(url: Optional[str]) -> str:
    return url or os.environ.get("TULPA_REGISTRY") or "the default registry"
