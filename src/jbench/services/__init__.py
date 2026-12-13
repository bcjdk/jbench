import contextlib

from ..actionlog import ActionLog, new_op_id
from ..config import Config
from ..errors import ExitCode, JbenchError


async def verify_identity(adapter, cfg: Config, log: ActionLog) -> None:
    """Raise AUTH if the token's account differs from the configured one."""
    actual, _ = await adapter.myself()
    if actual == cfg.account_id:
        return
    with contextlib.suppress(Exception):  # the mismatch error matters more than the log entry
        log.append(new_op_id(), "identity", "mismatch", expected=cfg.account_id, actual=actual)
    raise JbenchError(ExitCode.AUTH, "identity_mismatch",
                      "token belongs to a different account — run `jbench init`")
