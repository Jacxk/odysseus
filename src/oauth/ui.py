"""OAuth HTML pages."""

from __future__ import annotations

import html


def oauth_result_page(title: str, message: str, *, success: bool = False) -> str:
    color = "#50fa7b" if success else "#ff5555"
    return f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>{html.escape(title)} — Odysseus</title>
<style>body{{font-family:system-ui,sans-serif;background:#0f0f0f;color:#e0e0e0;
display:flex;justify-content:center;align-items:center;min-height:100vh;margin:0}}
.card{{background:#1a1a1a;border:1px solid #333;border-radius:12px;padding:2rem;max-width:480px;text-align:center}}
h1{{color:{color};font-size:1.2rem}}p{{color:#aaa;font-size:0.9rem;line-height:1.6}}</style></head>
<body><div class="card"><h1>{html.escape(title)}</h1><p>{html.escape(message)}</p>
<script>setTimeout(()=>window.close(),2500)</script></div></body></html>"""
