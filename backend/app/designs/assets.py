"""Deterministic visual-asset selection for social templates."""
import re


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[\w\u0600-\u06ff]+", (text or "").casefold()) if len(t) > 2}


def choose_best_image(items: list[dict], content_text: str, template_key: str) -> dict | None:
    """Choose a relevant image conservatively; return None when there is no useful signal."""
    images = [m for m in items if m.get("kind") == "image" and m.get("id")]
    if not images:
        return None
    wanted = _tokens(content_text)
    vertical = template_key == "announcement_story"
    scored: list[tuple[int, float, dict]] = []
    for item in images:
        words = _tokens(f"{item.get('description', '')} {item.get('filename', '')}")
        score = len(wanted & words) * 20
        width, height = int(item.get("width") or 0), int(item.get("height") or 0)
        if width and height:
            ratio = height / width
            if vertical and ratio >= 1.15:
                score += 8
            elif not vertical and 0.75 <= ratio <= 1.4:
                score += 4
        if item.get("focus"):
            score += 1
        scored.append((score, float(item.get("created_at") or 0), item))
    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    best_score, _, best = scored[0]
    if best_score <= 0 and len(images) > 1:
        return None
    return best
