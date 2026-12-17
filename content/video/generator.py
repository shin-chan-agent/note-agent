from content.video.prompt import get_video_prompt

from utils.gemini_client import call_gemini

from config import GEMINI_MODEL_VIDEO


def generate_video_scripts(client, article):
    """
    記事から30秒の
    ショート動画台本を生成する。
    """

    prompt = get_video_prompt(article)

    response = call_gemini(
        client,
        model=GEMINI_MODEL_VIDEO,
        contents=prompt,
        operation="video_generation",
    )

    video_30 = response.text.strip()

    return video_30