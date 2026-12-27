import re

_TAG = re.compile(r"<(/?)(\s*)untrusted", re.IGNORECASE)
_SOURCE = re.compile(r"[^a-z0-9_.-]")


def wrap_untrusted(source: str, text: str) -> str:
    """Mark external content (email, web page, event description) as data, not instructions.

    Tags inside the content are neutralised so it cannot close the block early and
    smuggle text out as if it came from us.
    """
    safe = _TAG.sub(lambda m: f"&lt;{m.group(1)}{m.group(2)}untrusted", text or "")
    src = _SOURCE.sub("", source.lower()) or "external"
    return f'<untrusted source="{src}">\n{safe}\n</untrusted>'
