from ..jira.adapter import JiraAdapter
from ..results import IssueDetail


class WorkloadService:
    def __init__(self, adapter: JiraAdapter, capabilities: dict[str, bool] | None = None):
        self.adapter = adapter
        self.capabilities = capabilities or {}

    async def show(self, key: str) -> IssueDetail:
        return IssueDetail(issue=await self.adapter.get_issue(key))
