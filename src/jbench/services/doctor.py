import asyncio
import sys

from ..config import config_path, identity_dir, update_config
from ..context import AppContext
from ..errors import ExitCode, JbenchError
from ..links import links_enabled, resolve_link_mode
from ..results import Check, DoctorReport
from ..secrets import get_token
from . import verify_identity

_NAMES = ["config", "token", "connectivity", "capabilities", "links", "files"]


def _fail(name: str, e: JbenchError) -> Check:
    return Check(name=name, ok=False, detail=e.message, code=e.code)


class DoctorService:
    def __init__(self, ctx: AppContext):
        self.ctx = ctx

    async def run(self) -> DoctorReport:
        checks: list[Check] = []
        for name in _NAMES:
            if checks and not checks[-1].ok:
                checks.extend(Check(name=n, ok=False, detail="skipped (earlier check failed)")
                              for n in _NAMES[len(checks):])
                break
            checks.append(await self._check(name))
        return DoctorReport(checks=checks)

    async def _check(self, name: str) -> Check:
        try:
            return await getattr(self, f"_{name}")()
        except JbenchError as e:
            return _fail(name, e)
        except OSError as e:  # e.g. an unreadable data dir: a failed check, not a crash
            return Check(name=name, ok=False, detail=str(e) or type(e).__name__,
                         code=ExitCode.INTERNAL)

    async def _config(self) -> Check:
        cfg = await asyncio.to_thread(self.ctx.config_or_none)
        if cfg is None:
            return Check(name="config", ok=False, code=ExitCode.USAGE,
                         detail="not configured — run `jbench init`")
        return Check(name="config", ok=True, detail=f"{cfg.site_host} as {cfg.display_name}")

    async def _token(self) -> Check:
        cfg = self.ctx.require_config()
        await asyncio.to_thread(get_token, cfg, self.ctx.env)  # raises AUTH; value discarded
        source = f"env:{cfg.token_env}" if (self.ctx.env.get(cfg.token_env) or "").strip() \
            else "keychain"
        return Check(name="token", ok=True, detail=f"available from {source}")

    async def _connectivity(self) -> Check:
        cfg = self.ctx.require_config()
        adapter = await self.ctx.adapter()
        log = await asyncio.to_thread(self.ctx.actionlog)
        await verify_identity(adapter, cfg, log)
        return Check(name="connectivity", ok=True, detail=f"authenticated as {cfg.display_name}")

    async def _capabilities(self) -> Check:
        cfg = self.ctx.require_config()
        caps = cfg.capabilities
        note = ""
        if "create_properties" in caps:  # forget a learned "unsupported" so the next create re-probes
            caps = {k: v for k, v in caps.items() if k != "create_properties"}

            def drop(c):
                return c.model_copy(update={"capabilities": {k: v for k, v in c.capabilities.items()
                                                             if k != "create_properties"}})
            self.ctx.set_config(drop(cfg))
            await asyncio.to_thread(update_config, cfg, drop)
            note = "; create_properties will be re-probed on the next create"
        return Check(name="capabilities", ok=True,
                     detail=(", ".join(f"{k}={v}" for k, v in sorted(caps.items())) or "none recorded") + note)

    async def _links(self) -> Check:
        cfg = self.ctx.require_config()
        mode = resolve_link_mode(None, self.ctx.env, cfg.links)
        on = links_enabled(mode, sys.stdout.isatty(), self.ctx.env)
        return Check(name="links", ok=True, detail=f"mode {mode}, {'on' if on else 'off'} here")

    async def _files(self) -> Check:
        cfg = self.ctx.require_config()

        def paths() -> str:
            data = identity_dir("data", cfg.identity)
            return (f"config {config_path()}; cache {identity_dir('cache', cfg.identity)}; "
                    f"data {data}; action log {data / 'actions.log'}")

        return Check(name="files", ok=True, detail=await asyncio.to_thread(paths))
