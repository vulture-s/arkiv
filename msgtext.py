"""A filled-in sentence that still knows its template (see apimsg.py).

On its own, without the web framework, because the modules that need it
(corrections.py, settings.py) are also imported by the command-line tools.
"""
from typing import Any, Dict, Iterable, List


def clean_params(params: Dict[str, Any]) -> Dict[str, Any]:
    # JSON-safe and stable: numbers stay numbers (the UI may format them), the
    # rest becomes the same text str.format would have printed.
    return {k: (v if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v))
            for k, v in params.items()}


class Text(str):
    """A filled-in sentence that still knows its template. For a reason found deep in
    plain Python (a ValueError, a return value) that a router sends on later: it is an
    ordinary str everywhere else, and `error_from` / `text_fields` get the key back."""

    key: str
    params: Dict[str, Any]
    tr_params: List[str]

    def __new__(cls, key: str, tr_params: Iterable[str] = (), **params: Any) -> "Text":
        self = super().__new__(cls, key.format(**params))
        self.key, self.params, self.tr_params = key, clean_params(params), list(tr_params)
        return self
