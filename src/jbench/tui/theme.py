"""Semantic colour roles as Textual theme variables (`$jb-<role>`).

Defaults use the terminal's ANSI palette; `[theme]` config entries override valid roles. Colour is
never the only carrier of meaning (text markers stay); `NO_COLOR` is handled by Textual itself."""
from rich.style import Style
from textual.color import Color, ColorParseError

ROLES = ("selected", "context", "link", "pending", "failed", "uncertain", "stale", "muted", "lane-header",
         "status")
DEFAULTS = {
    "selected": "ansi_bright_cyan", "context": "ansi_bright_green", "link": "ansi_blue",
    "pending": "ansi_yellow", "failed": "ansi_red", "uncertain": "ansi_magenta",
    "stale": "ansi_yellow", "muted": "ansi_white", "lane-header": "ansi_bright_white",
    "status": "ansi_cyan",
}


def resolve(overrides: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """Role -> colour string (defaults plus valid overrides) and one warning per ignored entry."""
    out, warnings = dict(DEFAULTS), []
    for role, value in overrides.items():
        try:
            if role not in ROLES:
                raise ValueError("unknown role")
            Color.parse(value)
        except (ValueError, ColorParseError):
            warnings.append(f"theme: ignoring {role!r} = {value!r} (known roles: {', '.join(ROLES)})")
            continue
        out[role] = value
    return out, warnings


def variables(overrides: dict[str, str]) -> dict[str, str]:
    return {f"jb-{r}": v for r, v in resolve(overrides)[0].items()}


def role_styles(css_variables: dict[str, str]) -> dict[str, Style]:
    """Rich foreground styles for text built outside CSS (cards, lane headers)."""
    out = {r: Style(color=Color.parse(css_variables.get(f"jb-{r}", DEFAULTS[r])).rich_color) for r in ROLES}
    if (panel := css_variables.get("panel")):  # lane-header band; not a themable role
        try:
            out["band"] = Style(bgcolor=Color.parse(panel).rich_color)
        except ColorParseError:
            pass
    return out
