"""Gemini helpers with strict local-only safety enforcement.
Paid external API calls are disabled at the application level to guarantee zero unexpected costs.
"""
import base64
import json
import os
import re

LOCAL_ONLY = True  # Enforce 100% free local operation; disable paid external API requests


def key():
    if LOCAL_ONLY:
        return None
    return os.environ.get("AISTUDIOKEY") or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")


def _post(model, body, timeout=120, tag="misc"):
    if LOCAL_ONLY:
        raise RuntimeError(
            "External paid API calls are disabled at the application level. "
            "ClipForge is operating in 100% Local AI mode with zero external cloud costs."
        )
    return {}


def _img(b):
    return {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(b).decode()}}


def text_json(model, prompt, images=None, tag="misc", think=None):
    if LOCAL_ONLY:
        # Transparently return None or fallback in local mode
        return None
    return None


def judge(model, transcript, source_title):
    """In local mode, judging is handled by the local ranking engine (clipforge.ranking)."""
    return None


def image(model, prompt, refs=None, aspect="9:16", tag="thumbnail"):
    """In local mode, thumbnails are generated directly from authentic video frames via FFmpeg."""
    raise RuntimeError("External image generation API disabled. Local frame extraction is active.")
