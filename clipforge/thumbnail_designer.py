"""ClipForge High-Impact Thumbnail & Cover Designer.
Generates visually compelling, high-contrast thumbnails and vertical covers for YouTube Shorts:
- Automatic Frame Selection using Laplacian Sharpness & Contrast Scoring
- 4 Distinct Professional Presets:
    1. bold_punch: High-contrast yellow/white impact text, thick black outline, corner badge.
    2. tech_telemetry: Cyberpunk cyan/white HUD, scanlines, framing brackets, telemetry info.
    3. cinematic_minimal: Elegant letterbox vignette, bold white typography, neon accent line.
    4. split_comparison: High-energy comparison format with VS badge.
- Dual Aspect Ratio Output:
    - 9:16 Vertical Cover (1080x1920) for Shorts feed, Instagram Reels, TikTok
    - 16:9 Landscape Thumbnail (1280x720) for YouTube player, playlists, and desktop embeds
- 100% Local: Uses OpenCV and Pillow with zero cloud dependencies.
"""

import math
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont


def _get_best_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    """Attempts to find a bold, punchy system font on Windows, falling back to default."""
    candidates = [
        "C:/Windows/Fonts/impact.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/tahomabd.ttf",
        "C:/Windows/Fonts/verdana.ttf",
    ] if bold else [
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/tahoma.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    try:
        return ImageFont.load_default()
    except Exception:
        return None


def select_best_frame(
    video_path: Path,
    target_timestamp: Optional[float] = None,
    sample_count: int = 15
) -> Tuple[np.ndarray, float]:
    """Scans video for the optimal thumbnail frame using Laplacian sharpness and color saturation.
    If target_timestamp is given, extracts the frame nearest to that timestamp.
    Returns (BGR image array, timestamp).
    """
    if not video_path.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video file: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1)
    duration = total_frames / fps

    if target_timestamp is not None:
        target_timestamp = max(0.0, min(duration - 0.1, target_timestamp))
        cap.set(cv2.CAP_PROP_POS_MSEC, target_timestamp * 1000.0)
        ret, frame = cap.read()
        cap.release()
        if ret and frame is not None:
            return frame, target_timestamp
        raise RuntimeError(f"Could not read frame at timestamp {target_timestamp}s")

    # Sample evenly across the video (skip first 10% and last 10% to avoid fade-in/fade-out)
    start_sec = max(0.5, duration * 0.1)
    end_sec = max(start_sec + 1.0, duration * 0.9)
    timestamps = np.linspace(start_sec, end_sec, sample_count)

    best_score = -1.0
    best_frame = None
    best_time = 0.0

    for t in timestamps:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
        ret, frame = cap.read()
        if not ret or frame is None:
            continue

        # Score calculation:
        # 1. Sharpness via Laplacian variance
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        sharpness = cv2.Laplacian(gray, cv2.CV_64F).var()

        # 2. Color saturation via HSV
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        saturation = hsv[:, :, 1].mean()

        # 3. Luminance balance (penalize completely dark or blown out frames)
        brightness = gray.mean()
        brightness_penalty = 1.0
        if brightness < 40:
            brightness_penalty = brightness / 40.0
        elif brightness > 220:
            brightness_penalty = (255 - brightness) / 35.0

        score = (sharpness * 0.6 + saturation * 1.5) * max(0.1, brightness_penalty)
        if score > best_score:
            best_score = score
            best_frame = frame.copy()
            best_time = float(t)

    cap.release()
    if best_frame is None:
        raise RuntimeError("No valid frames could be extracted from video.")

    return best_frame, best_time


def _draw_text_with_outline(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[int, int],
    text: str,
    font: ImageFont.ImageFont,
    fill_color: str = "#FFFFFF",
    outline_color: str = "#000000",
    outline_width: int = 6,
    shadow_offset: Tuple[int, int] = (4, 4),
    shadow_color: str = "#000000AA"
):
    """Renders bold text with thick outline and drop shadow for maximum readability on video footage."""
    x, y = xy

    # Drop shadow
    if shadow_offset:
        sx, sy = shadow_offset
        draw.text((x + sx, y + sy), text, font=font, fill=shadow_color)

    # Outline
    if outline_width > 0:
        for dx in range(-outline_width, outline_width + 1):
            for dy in range(-outline_width, outline_width + 1):
                if dx * dx + dy * dy <= outline_width * outline_width:
                    draw.text((x + dx, y + dy), text, font=font, fill=outline_color)

    # Foreground text
    draw.text((x, y), text, font=font, fill=fill_color)


def _draw_badge(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[int, int],
    text: str,
    font: ImageFont.ImageFont,
    bg_color: str = "#E50914",
    text_color: str = "#FFFFFF",
    padding: Tuple[int, int] = (16, 8),
    border_radius: int = 8
):
    """Draws a rounded badge pill with background."""
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    x, y = xy
    px, py = padding
    box = [x, y, x + tw + px * 2, y + th + py * 2]

    # Draw rounded rectangle
    draw.rounded_rectangle(box, radius=border_radius, fill=bg_color)
    draw.text((x + px, y + py - 2), text, font=font, fill=text_color)
    return box[2] - box[0], box[3] - box[1]


def render_thumbnail(
    frame_bgr: np.ndarray,
    headline: str = "GTA 6 NEXT-GEN",
    subheadline: Optional[str] = "PHYSICS BREAKDOWN",
    badge_text: Optional[str] = "4K 60FPS",
    preset: str = "bold_punch",
    aspect_ratio: str = "9:16",
    primary_color: str = "#FFD700"  # Vibrant Gold
) -> Image.Image:
    """Renders a production-grade thumbnail on the selected frame.
    Supports aspect_ratio '9:16' (1080x1920) or '16:9' (1280x720).
    """
    # 1. Determine target dimensions
    if aspect_ratio == "9:16":
        target_w, target_h = 1080, 1920
    else:
        target_w, target_h = 1280, 720

    # 2. Resize and crop frame to fit exact aspect ratio
    src_h, src_w = frame_bgr.shape[:2]
    src_aspect = src_w / src_h
    tgt_aspect = target_w / target_h

    if src_aspect > tgt_aspect:
        # Source is wider than target -> crop left & right
        crop_w = int(src_h * tgt_aspect)
        offset_x = (src_w - crop_w) // 2
        cropped = frame_bgr[:, offset_x:offset_x + crop_w]
    else:
        # Source is taller than target -> crop top & bottom
        crop_h = int(src_w / tgt_aspect)
        offset_y = (src_h - crop_h) // 2
        cropped = frame_bgr[offset_y:offset_y + crop_h, :]

    resized = cv2.resize(cropped, (target_w, target_h), interpolation=cv2.INTER_LANCZOS4)
    # Convert BGR to RGB PIL Image
    img = Image.fromarray(cv2.cvtColor(resized, cv2.COLOR_BGR2RGB))

    # 3. Enhance contrast and saturation for thumbnail vibrancy
    enhancer_contrast = ImageEnhance.Contrast(img)
    img = enhancer_contrast.enhance(1.18)
    enhancer_color = ImageEnhance.Color(img)
    img = enhancer_color.enhance(1.25)

    draw = ImageDraw.Draw(img, "RGBA")

    # 4. Preset Styles
    headline_clean = headline.upper().strip()
    sub_clean = subheadline.upper().strip() if subheadline else None
    badge_clean = badge_text.upper().strip() if badge_text else None

    if preset == "bold_punch":
        # Vignette at top & bottom for text readability
        vignette = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        vdraw = ImageDraw.Draw(vignette)
        # Top gradient
        for y in range(int(target_h * 0.35)):
            alpha = int(180 * (1.0 - y / (target_h * 0.35)))
            vdraw.line([(0, y), (target_w, y)], fill=(0, 0, 0, alpha))
        # Bottom gradient
        for y in range(int(target_h * 0.65), target_h):
            progress = (y - target_h * 0.65) / (target_h * 0.35)
            alpha = int(210 * progress)
            vdraw.line([(0, y), (target_w, y)], fill=(0, 0, 0, alpha))
        img = Image.alpha_composite(img.convert("RGBA"), vignette).convert("RGB")
        draw = ImageDraw.Draw(img, "RGBA")

        # Fonts
        base_size = 90 if aspect_ratio == "9:16" else 68
        f_head = _get_best_font(base_size, bold=True)
        f_sub = _get_best_font(int(base_size * 0.52), bold=True)
        f_badge = _get_best_font(int(base_size * 0.36), bold=True)

        # Badge at top left
        if badge_clean:
            badge_x = 50 if aspect_ratio == "9:16" else 40
            badge_y = 120 if aspect_ratio == "9:16" else 40
            _draw_badge(draw, (badge_x, badge_y), badge_clean, f_badge, bg_color="#E50914", text_color="#FFFFFF")

        # Headline at upper-center or upper-third
        top_y = 220 if aspect_ratio == "9:16" else 90
        bbox_h = draw.textbbox((0, 0), headline_clean, font=f_head)
        hw = bbox_h[2] - bbox_h[0]
        hx = max(30, (target_w - hw) // 2)

        _draw_text_with_outline(
            draw, (hx, top_y), headline_clean, f_head,
            fill_color=primary_color, outline_color="#000000", outline_width=8
        )

        # Subheadline right below headline
        if sub_clean:
            bbox_s = draw.textbbox((0, 0), sub_clean, font=f_sub)
            sw = bbox_s[2] - bbox_s[0]
            sx = max(30, (target_w - sw) // 2)
            sub_y = top_y + (bbox_h[3] - bbox_h[0]) + 20
            _draw_text_with_outline(
                draw, (sx, sub_y), sub_clean, f_sub,
                fill_color="#FFFFFF", outline_color="#000000", outline_width=6
            )

    elif preset == "tech_telemetry":
        # Futuristic cyberpunk telemetry overlay
        overlay = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        # Cyan corner brackets
        bracket_col = (0, 240, 255, 220)
        bw = 60
        thick = 4
        # Top-left bracket
        odraw.line([(30, 30), (30 + bw, 30)], fill=bracket_col, width=thick)
        odraw.line([(30, 30), (30, 30 + bw)], fill=bracket_col, width=thick)
        # Bottom-right bracket
        odraw.line([(target_w - 30, target_h - 30), (target_w - 30 - bw, target_h - 30)], fill=bracket_col, width=thick)
        odraw.line([(target_w - 30, target_h - 30), (target_w - 30, target_h - 30 - bw)], fill=bracket_col, width=thick)

        # Scanline bar across middle-bottom
        odraw.rectangle([0, target_h - 180, target_w, target_h - 176], fill=(0, 240, 255, 180))
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        draw = ImageDraw.Draw(img, "RGBA")

        base_size = 85 if aspect_ratio == "9:16" else 62
        f_head = _get_best_font(base_size, bold=True)
        f_sub = _get_best_font(int(base_size * 0.48), bold=True)
        f_badge = _get_best_font(int(base_size * 0.34), bold=True)

        if badge_clean:
            _draw_badge(draw, (50, 60), f"// {badge_clean}", f_badge, bg_color="#00F0FF", text_color="#050510")

        # Lower-third technical typography
        ty = target_h - 380 if aspect_ratio == "9:16" else target_h - 220
        _draw_text_with_outline(
            draw, (50, ty), headline_clean, f_head,
            fill_color="#00F0FF", outline_color="#000000", outline_width=7
        )
        if sub_clean:
            bbox_h = draw.textbbox((0, 0), headline_clean, font=f_head)
            _draw_text_with_outline(
                draw, (50, ty + (bbox_h[3] - bbox_h[0]) + 15), sub_clean, f_sub,
                fill_color="#FFFFFF", outline_color="#000000", outline_width=5
            )

    elif preset == "cinematic_minimal":
        # Cinematic letterbox gradient and refined typography
        vignette = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        vdraw = ImageDraw.Draw(vignette)
        for y in range(int(target_h * 0.70), target_h):
            progress = (y - target_h * 0.70) / (target_h * 0.30)
            vdraw.line([(0, y), (target_w, y)], fill=(5, 5, 10, int(220 * progress)))
        img = Image.alpha_composite(img.convert("RGBA"), vignette).convert("RGB")
        draw = ImageDraw.Draw(img, "RGBA")

        base_size = 80 if aspect_ratio == "9:16" else 58
        f_head = _get_best_font(base_size, bold=True)
        f_sub = _get_best_font(int(base_size * 0.45), bold=False)

        # Centered lower-third
        bbox_h = draw.textbbox((0, 0), headline_clean, font=f_head)
        hw = bbox_h[2] - bbox_h[0]
        hx = max(30, (target_w - hw) // 2)
        hy = target_h - 320 if aspect_ratio == "9:16" else target_h - 180

        _draw_text_with_outline(
            draw, (hx, hy), headline_clean, f_head,
            fill_color="#FFFFFF", outline_color="#000000", outline_width=6
        )

        # Neon accent bar below headline
        bar_w = int(hw * 0.6)
        bar_x = (target_w - bar_w) // 2
        bar_y = hy + (bbox_h[3] - bbox_h[0]) + 12
        draw.line([(bar_x, bar_y), (bar_x + bar_w, bar_y)], fill="#FF0055", width=4)

        if sub_clean:
            bbox_s = draw.textbbox((0, 0), sub_clean, font=f_sub)
            sw = bbox_s[2] - bbox_s[0]
            sx = max(30, (target_w - sw) // 2)
            _draw_text_with_outline(
                draw, (sx, bar_y + 16), sub_clean, f_sub,
                fill_color="#E0E0E0", outline_color="#000000", outline_width=4
            )

    else:  # split_comparison or default
        base_size = 80 if aspect_ratio == "9:16" else 58
        f_head = _get_best_font(base_size, bold=True)
        f_sub = _get_best_font(int(base_size * 0.5), bold=True)
        f_badge = _get_best_font(int(base_size * 0.4), bold=True)

        if badge_clean:
            _draw_badge(draw, (40, 40), badge_clean, f_badge, bg_color="#FF4500", text_color="#FFFFFF")

        top_y = 180 if aspect_ratio == "9:16" else 80
        _draw_text_with_outline(
            draw, (40, top_y), headline_clean, f_head,
            fill_color="#FFD700", outline_color="#000000", outline_width=7
        )
        if sub_clean:
            bbox_h = draw.textbbox((0, 0), headline_clean, font=f_head)
            _draw_text_with_outline(
                draw, (40, top_y + (bbox_h[3] - bbox_h[0]) + 15), sub_clean, f_sub,
                fill_color="#FFFFFF", outline_color="#000000", outline_width=5
            )

    return img


def generate_thumbnail_package(
    video_path: Path,
    output_dir: Path,
    headline: str = "GTA 6 NEXT-GEN",
    subheadline: Optional[str] = "GRAPHICS DEEP DIVE",
    badge_text: Optional[str] = "4K 60FPS",
    preset: str = "bold_punch",
    timestamp: Optional[float] = None
) -> Dict[str, Any]:
    """Generates both 9:16 vertical cover and 16:9 thumbnail for a video.
    Saves outputs to output_dir:
    - cover_9_16.jpg (1080x1920)
    - thumbnail_16_9.jpg (1280x720)
    - thumbnail.jpg (copy of 16:9 for API compatibility)
    Returns metadata dict with file paths and selection info.
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Select best frame
    frame, frame_time = select_best_frame(video_path, target_timestamp=timestamp)

    # 2. Render 9:16 Vertical Cover
    cover_img = render_thumbnail(
        frame_bgr=frame,
        headline=headline,
        subheadline=subheadline,
        badge_text=badge_text,
        preset=preset,
        aspect_ratio="9:16"
    )
    cover_path = output_dir / "cover_9_16.jpg"
    cover_img.save(str(cover_path), format="JPEG", quality=92)

    # 3. Render 16:9 Landscape Thumbnail
    thumb_img = render_thumbnail(
        frame_bgr=frame,
        headline=headline,
        subheadline=subheadline,
        badge_text=badge_text,
        preset=preset,
        aspect_ratio="16:9"
    )
    thumb_path = output_dir / "thumbnail_16_9.jpg"
    thumb_img.save(str(thumb_path), format="JPEG", quality=92)

    # Also save standard thumbnail.jpg for YouTube upload compatibility
    default_thumb = output_dir / "thumbnail.jpg"
    thumb_img.save(str(default_thumb), format="JPEG", quality=92)

    return {
        "frame_timestamp": round(frame_time, 2),
        "preset": preset,
        "headline": headline,
        "subheadline": subheadline,
        "badge_text": badge_text,
        "cover_9_16_path": str(cover_path),
        "thumbnail_16_9_path": str(thumb_path),
        "thumbnail_default_path": str(default_thumb),
        "note": "Custom thumbnails apply to YouTube desktop & tablet player. On mobile Shorts shelf, YouTube dynamically extracts vertical frames."
    }
