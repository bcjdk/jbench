"""Provisional renderer; Task 7 completes it."""
import json

from ..errors import JbenchError
from ..results import HelpText, IssueDetail, Message, Result


def render(result: Result, output: str, site: str | None, links: bool) -> str:
    if isinstance(result, (HelpText, Message)):
        return result.text
    if output == "json":
        return result.model_dump_json()
    if isinstance(result, IssueDetail):
        i = result.issue
        return f"{i.key}  {i.summary}  [{i.status}]"
    return str(result)


def render_error(err: JbenchError, as_json: bool) -> str:
    if as_json:
        return json.dumps({"error": {"code": int(err.code), "category": err.category,
                                     "message": err.message, **err.extra}})
    return f"error: {err.message}"
