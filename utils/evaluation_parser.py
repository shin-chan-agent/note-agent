import re


def _extract_score(text, label):
    """
    SCORE / SEOの数値を抽出する。

    未記載・形式不正・0〜100の範囲外はNoneとする。
    0点は有効な評価値として扱う。
    """

    if not isinstance(text, str):
        return None

    pattern = rf"^\s*(?:\*\*)?{label}(?:\*\*)?\s*:\s*(\d{{1,3}})\s*(?:点)?\s*$"

    match = re.search(
        pattern,
        text,
        re.IGNORECASE | re.MULTILINE,
    )

    if not match:
        return None

    score = int(match.group(1))

    if not 0 <= score <= 100:
        return None

    return score


def extract_score(text):
    return _extract_score(
        text,
        "SCORE",
    )


def extract_seo_score(text):
    return _extract_score(
        text,
        "SEO",
    )


def extract_duplicate_result(text):
    if not isinstance(text, str):
        return None

    match = re.search(
        r"^\s*(?:\*\*)?DUPLICATE(?:\*\*)?\s*:\s*(OK|NG)\s*$",
        text,
        re.IGNORECASE | re.MULTILINE,
    )

    return match.group(1).upper() if match else None


def extract_latest_result(text):
    if not isinstance(text, str):
        return None

    match = re.search(
        r"^\s*(?:\*\*)?LATEST(?:\*\*)?\s*:\s*(OK|NG)\s*$",
        text,
        re.IGNORECASE | re.MULTILINE,
    )

    return match.group(1).upper() if match else None


def _extract_improvement_section(text, heading):
    """指定された改善セクションを抽出する。"""

    match = re.search(
        rf"【{heading}】\s*(.*?)(?=【(?:必須|推奨)】|$)",
        text,
        re.DOTALL,
    )

    if not match:
        return ""

    section = match.group(1).strip()
    normalized = re.sub(r"[\s。．.!！]+", "", section)

    if normalized in ("", "なし", "改善点なし", "該当なし"):
        return ""

    return section


def extract_improvements(text):
    """必須・推奨の両方を抽出し、リライト指示として返す。"""

    if not isinstance(text, str):
        return ""

    required = _extract_improvement_section(text, "必須")
    recommended = _extract_improvement_section(text, "推奨")

    sections = []

    if required:
        sections.append(f"【必須改善】\n{required}")

    if recommended:
        sections.append(f"【推奨改善】\n{recommended}")

    return "\n\n".join(sections)


def parse_evaluation(text):
    return {
        "score": extract_score(text),
        "seo_score": extract_seo_score(text),
        "duplicate": extract_duplicate_result(text),
        "latest": extract_latest_result(text),
        "improvements": extract_improvements(text),
    }