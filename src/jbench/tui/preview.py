"""Issue preview overlay (every reference numbered and clickable) and the card context menu."""
from typing import TYPE_CHECKING, ClassVar

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from ..cli.render import render_error
from ..errors import JbenchError
from ..links import ISSUE_RE, click_style, sanitize
from ..models import Issue
from ..requests import ShowRequest
from .board import RefLinks
from .tui_ui import TuiUi

if TYPE_CHECKING:
    from .app import JbenchApp

HINT = "1–9 or tab+enter open a reference · o open issue · esc close"


class LinkText(RefLinks, Static):
    """Static whose `open_ref` spans open Jira references."""


class RefItem(LinkText, can_focus=True):
    BINDINGS: ClassVar[list[BindingType]] = [Binding("enter", "open", "Open")]

    def __init__(self, n: int, label: str, ref: str, summary: str = ""):
        link = click_style(ref)  # None for a key that fails validation: plain text
        text = Text(f"[{n}] {sanitize(label)}  ")
        text.append(sanitize(ref), link)
        if summary:
            text.append("  ")
            text.append(sanitize(summary), link)
        super().__init__(text, markup=False)
        self.ref = ref

    def action_open(self) -> None:
        self.action_open_ref(self.ref)


class _Box(VerticalScroll, can_focus=False):
    pass


class PreviewScreen(RefLinks, ModalScreen[None]):
    DEFAULT_CSS = """
    PreviewScreen { align: center middle; }
    PreviewScreen > _Box { width: 90%; max-width: 110; height: auto; max-height: 90%;
                           border: round $accent; background: $surface; padding: 0 1; }
    PreviewScreen Static { height: auto; }
    PreviewScreen #preview-head { text-style: bold; }
    PreviewScreen #preview-refs { height: auto; margin: 1 0; }
    PreviewScreen RefItem:focus { text-style: bold reverse; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "dismiss", "Close"),
        Binding("o", "open_issue", "Open issue"),
        *[Binding(str(n), f"open_nth({n})", show=False) for n in range(1, 10)],
    ]

    def __init__(self, issue_id: str):
        super().__init__()
        self.issue_id = issue_id
        self.key: str | None = None

    @property
    def _app(self) -> "JbenchApp":
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        with _Box():
            yield LinkText("", id="preview-head", markup=False)
            yield Static("", id="preview-body", markup=False)
            yield _Box(id="preview-refs")
            yield Static(Text(HINT, style="dim"), markup=False)

    def on_mount(self) -> None:
        issue = self._app.store.get(self.issue_id)
        if issue is None:
            self._fail("", "issue is no longer on the board")
            return
        self.key = issue.key
        self._head().update(Text(f"loading {sanitize(issue.key)}…"))
        self.run_worker(self._load, exit_on_error=False)

    def _head(self) -> LinkText:
        return self.query_one("#preview-head", LinkText)

    async def _load(self) -> None:
        app, key = self._app, self.key or ""
        started = app.store.token()  # before the fetch: an older answer never wins
        try:
            result = await app.executor.run(ShowRequest(key=key), TuiUi(app))
        except JbenchError as e:
            self._fail(key, render_error(e, as_json=False))
            return
        except Exception as e:  # noqa: BLE001 - a preview must never take down the TUI
            self._fail(key, f"error: {sanitize(str(e))}")
            return
        app.store.update_issue(started, result.issue)  # same update as console `show`
        self._show(result.issue)

    def _fail(self, key: str, message: str) -> None:
        self._head().update(Text(sanitize(key)))
        self.query_one("#preview-body", Static).update(Text(message))

    def _show(self, i: Issue) -> None:
        link = click_style(i.key, ISSUE_RE)
        head = Text()
        head.append(sanitize(i.key), link)
        head.append("  ")
        head.append(sanitize(i.summary), link)
        self._head().update(head)
        body = f"Status: {sanitize(i.status)}   Type: {sanitize(i.issue_type)}"
        if i.priority:
            body += f"   Priority: {sanitize(i.priority)}"
        self.query_one("#preview-body", Static).update(Text(body))
        refs = [("Project", i.project.key, i.project.name)]
        if i.parent:
            refs.append(("Parent", i.parent.key, i.parent.summary))
        refs += [("Subtask", r.key, r.summary) for r in i.subtasks]
        refs += [(r.relation or "Link", r.key, r.summary) for r in i.links]
        box = self.query_one("#preview-refs", _Box)
        box.remove_children()
        box.mount_all(RefItem(n, *r) for n, r in enumerate(refs, 1))

    def action_open_issue(self) -> None:
        if self.key:
            self.action_open_ref(self.key)

    def action_open_nth(self, n: int) -> None:
        items = list(self.query(RefItem))
        if 0 < n <= len(items):
            items[n - 1].action_open()


class _ScrollBox(VerticalScroll, can_focus=True):
    pass


class PendingPreviewScreen(ModalScreen[None]):
    """What you entered for a `?` card: plain `Text` (no markup, no links), scrollable."""

    DEFAULT_CSS = """
    PendingPreviewScreen { align: center middle; }
    PendingPreviewScreen > _ScrollBox { width: 90%; max-width: 110; height: auto; max-height: 90%;
                                        border: round $accent; background: $surface; padding: 0 1; }
    PendingPreviewScreen Static { height: auto; }
    PendingPreviewScreen #pending-head { text-style: bold; }
    PendingPreviewScreen #pending-body { margin: 1 0; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "dismiss", "Close")]

    def __init__(self, title: str, body: Text):
        super().__init__()
        self.title_text, self.body = title, body

    def compose(self) -> ComposeResult:
        with _ScrollBox():
            yield Static(Text(self.title_text), id="pending-head", markup=False)
            yield Static(self.body, id="pending-body", markup=False)
            yield Static(Text("↑↓ pgup/pgdn scroll · esc close", style="dim"), markup=False)


class ContextMenu(ModalScreen[str | None]):
    """Card menu; dismisses with "preview", "open", "status", "child" or None."""

    DEFAULT_CSS = """
    ContextMenu { align: left top; background: transparent; }
    ContextMenu > OptionList { width: 30; height: auto; border: round $accent;
                               background: $surface; constrain: inside inside; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "dismiss", "Close")]

    def __init__(self, issue_id: str, at: tuple[int, int] | None = None):
        super().__init__()
        self.issue_id, self.at = issue_id, at

    def compose(self) -> ComposeResult:
        menu = OptionList(
            Option("Preview", id="preview"),
            Option("Open in Jira", id="open"),
            Option("Change status…", id="status"),
            Option("New subtask…", id="child"),
        )
        if self.at is not None:
            menu.styles.offset = self.at
        yield menu

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def on_click(self, event: events.Click) -> None:
        if event.widget is self:  # click outside the menu
            self.dismiss(None)
