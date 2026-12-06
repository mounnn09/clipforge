"""Lightweight OCR & On-Screen Text Detection Engine.
Combines:
1. Fast OpenCV Pass-1 text-region proposal (horizontal gradient + morphological clustering)
   to locate chyrons, lower-thirds, slide text, and gaming corner HUD elements in ~2-4ms/frame.
2. Grounded VLM Pass-2 OCR extraction via Qwen3-VL on text-rich keyframes.
"""
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
import numpy as np
from . import ai_local

log = logging.getLogger("clipforge.ocr")

OCR_VLM_PROMPT = """Read all clearly visible on-screen text in this video frame.
Return ONLY a valid JSON object with these exact keys:
{
  "visible_text": ["exact readable phrases, labels, or numbers on screen"],
  "hud_elements": ["any game HUD, minimap, health bar, speedometer, or scorebug text"],
  "chyron_or_headline": "news banner, title overlay, or empty string",
  "slide_or_document_text": "presentation/whiteboard/code text or empty string",
  "has_game_hud": false
}
Do NOT invent text that is not visibly legible. If no text is legible, return empty lists and empty strings."""


def detect_text_regions(frame_bgr: np.ndarray) -> Dict[str, Any]:
    """Fast OpenCV text-region detector (~2-4ms/frame).
    Returns normalized bounding boxes and layout indicators (chyron, slide, corner HUD).
    """
    if frame_bgr is None or frame_bgr.size == 0:
        return {
            "text_density": 0.0,
            "region_count": 0,
            "has_chyron": False,
            "has_hud_corners": False,
            "has_slide_layout": False,
            "boxes": [],
        }

    h, w = frame_bgr.shape[:2]
    target_w = 480
    scale = target_w / max(1, w)
    sh = max(60, int(h * scale))
    small = cv2.resize(frame_bgr, (target_w, sh), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

    # Horizontal gradient highlights vertical character strokes arranged horizontally
    grad_x = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    grad_x = np.absolute(grad_x)
    max_g = float(np.max(grad_x))
    if max_g <= 1e-3:
        return {
            "text_density": 0.0,
            "region_count": 0,
            "has_chyron": False,
            "has_hud_corners": False,
            "has_slide_layout": False,
            "boxes": [],
        }
    grad_u8 = np.clip((grad_x / max_g) * 255.0, 0, 255).astype(np.uint8)
    _, thresh = cv2.threshold(grad_u8, 45, 255, cv2.THRESH_BINARY)

    # Connect adjacent characters horizontally into text line blobs
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 3))
    closed = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    boxes: List[Dict[str, float]] = []
    text_area = 0
    has_chyron = False
    has_hud_corners = False
    center_text_count = 0

    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        if bw < 18 or bh < 6 or bh > sh * 0.25:
            continue
        aspect = bw / max(1.0, float(bh))
        if aspect < 1.6:
            continue

        # Check local contrast inside box to reject smooth sky/gradient edges
        roi = gray[y:y + bh, x:x + bw]
        if float(np.std(roi)) < 22.0:
            continue

        nx = round(x / target_w, 3)
        ny = round(y / sh, 3)
        nw = round(bw / target_w, 3)
        nh = round(bh / sh, 3)
        boxes.append({"x": nx, "y": ny, "w": nw, "h": nh})
        text_area += bw * bh

        # Lower-third chyron / banner (exclude tiny bottom keycap/button prompts below y=0.93)
        if 0.72 <= ny <= 0.92 and nw >= 0.22 and nh >= 0.03:
            has_chyron = True
        # Corner HUD / scorebug (top-left, top-right, bottom-left, bottom-right, or right-edge menu list)
        if ((ny < 0.20 or ny > 0.75) and (nx < 0.28 or nx + nw > 0.72)) or (nx >= 0.76 and nw <= 0.22):
            has_hud_corners = True
        # Central slide / presentation / educational text strictly inside center canvas (away from corner/edge HUDs)
        if 0.15 <= ny <= 0.75 and 0.10 <= nx and (nx + nw) <= 0.85:
            center_text_count += 1

    density = round(min(1.0, text_area / max(1.0, float(target_w * sh))), 4)
    # Check bright uniform background typical of slides/whiteboards
    bright_bg_ratio = float(np.mean(gray > 210))
    has_slide_layout = bool(
        (bright_bg_ratio > 0.35 and center_text_count >= 2)
        or (center_text_count >= 5 and density >= 0.035 and not has_hud_corners)
    )

    return {
        "text_density": density,
        "region_count": len(boxes),
        "has_chyron": has_chyron,
        "has_hud_corners": has_hud_corners,
        "has_slide_layout": has_slide_layout,
        "boxes": boxes[:25],
    }


def parse_ocr_response(raw_text: str) -> Optional[Dict[str, Any]]:
    """Parse structured OCR JSON output from Qwen3-VL."""
    if not raw_text or not raw_text.strip():
        return None
    s = raw_text.strip()
    if "```json" in s:
        s = s.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in s:
        s = s.split("```", 1)[1].split("```", 1)[0].strip()
    st, en = s.find("{"), s.rfind("}")
    if st == -1 or en <= st:
        return None
    try:
        data = json.loads(s[st:en + 1])
        if not isinstance(data, dict):
            return None
        vis = [str(x).strip() for x in (data.get("visible_text") or []) if str(x).strip()]
        hud = [str(x).strip() for x in (data.get("hud_elements") or []) if str(x).strip()]
        chyron = str(data.get("chyron_or_headline") or "").strip()
        slide = str(data.get("slide_or_document_text") or "").strip()
        return {
            "visible_text": vis,
            "hud_elements": hud,
            "chyron_or_headline": chyron,
            "slide_or_document_text": slide,
            "has_game_hud": bool(data.get("has_game_hud", bool(hud))),
        }
    except Exception:
        return None


def extract_frame_ocr(
    image_path: Path,
    vlm_model: str = "qwen3-vl:4b",
    stage: str = "ocr_extraction",
) -> Dict[str, Any]:
    """Run VLM-backed semantic OCR on a keyframe if in genuine_ai mode and Ollama is available."""
    mode = ai_local.get_processing_mode()
    if mode != ai_local.MODE_GENUINE_AI or not ai_local.is_ollama_available():
        return {
            "visible_text": [],
            "hud_elements": [],
            "chyron_or_headline": "",
            "slide_or_document_text": "",
            "has_game_hud": False,
            "source": "cv_only",
        }
    res = ai_local.run_vlm_inference(
        image_path=Path(image_path),
        prompt=OCR_VLM_PROMPT,
        model=vlm_model,
        temperature=0.1,
        max_tokens=1200,
        stage=stage,
        max_dim=640,
    )
    parsed = parse_ocr_response(res.get("text", ""))
    if parsed:
        parsed["source"] = vlm_model
        return parsed
    return {
        "visible_text": [],
        "hud_elements": [],
        "chyron_or_headline": "",
        "slide_or_document_text": "",
        "has_game_hud": False,
        "source": "parse_empty",
    }
