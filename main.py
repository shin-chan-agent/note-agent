import os
import markdown

from datetime import datetime
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types

from theme_manager import (
    get_theme_and_angle,
    get_target_services,
    mark_combination_completed,
)

from article_history import (
    get_past_articles_text,
    save_article,
)

from content.article.prompt import get_article_prompt
from content.article.generator import (
    generate_article,
    extract_title,
)
from content.sns.generator import generate_sns_posts
from content.video.generator import generate_video_scripts

from utils.knowledge_manager import (
    get_article_knowledge,
    get_background_update_service,
    get_oldest_update_services,
    is_knowledge_too_old,
)

from utils.latest_info import fetch_latest_info

from utils.line_sender import (
    send_line_messages,
    create_text_message,
)
from utils.email_sender import send_email

from utils.logger import (
    log_info,
    log_warning,
    log_error,
)

from utils.gemini_client import GeminiDailyQuotaExceeded

from utils.content_saver import save_generated_contents

from config import (
    MIN_SCORE,
    MIN_SEO_SCORE,
)


def send_error_notification(
    error_type,
    error_message,
):
    """
    エラー発生時にLINEへ通知する。

    LINE通知自体の失敗で元のエラー処理を妨げない。
    """

    message = f"""🚨【Note AI Agent エラー】

エラー種別：
{error_type}

内容：
{error_message}

発生日時：
{datetime.now(
    ZoneInfo("Asia/Tokyo")
).strftime("%Y年%m月%d日 %H:%M:%S")}
"""

    try:
        send_line_messages(
            [
                create_text_message(message)
            ]
        )

        log_info(
            "エラー通知をLINEへ送信しました。"
        )

    except Exception as e:
        log_error(
            f"エラー通知のLINE送信にも失敗しました: {e}"
        )


def log_update_result(label, result):
    """fetch_latest_infoの結果を誤解のない形でログに出す。"""

    succeeded = result.get("succeeded", [])
    failed = result.get("failed", [])
    skipped = result.get("skipped", [])

    if failed:
        log_warning(
            f"{label}は一部失敗しました。"
            f"成功: {succeeded} / 失敗: {failed} / スキップ: {skipped}"
        )
    else:
        log_info(
            f"{label}が完了しました。"
            f"成功: {succeeded} / スキップ: {skipped}"
        )


def generate_and_send():

    # ========================================
    # GitHub Secrets設定チェック
    # ========================================

    required_secrets = {
        "GEMINI_API_KEY": os.getenv("GEMINI_API_KEY"),
        "LINE_CHANNEL_ACCESS_TOKEN": os.getenv(
            "LINE_CHANNEL_ACCESS_TOKEN"
        ),
        "LINE_USER_ID": os.getenv("LINE_USER_ID"),
        "SMTP_SERVER": os.getenv("SMTP_SERVER"),
        "SMTP_PORT": os.getenv("SMTP_PORT"),
        "SMTP_USER": os.getenv("SMTP_USER"),
        "SMTP_PASSWORD": os.getenv("SMTP_PASSWORD"),
        "SENDER_EMAIL": os.getenv("SENDER_EMAIL"),
        "RECIPIENT_EMAIL": os.getenv("RECIPIENT_EMAIL"),
    }

    missing_secrets = [
        name
        for name, value in required_secrets.items()
        if not value
    ]

    if missing_secrets:
        message = (
            "GitHub Secretsの設定が不足しています: "
            + ", ".join(missing_secrets)
        )

        log_error(message)

        send_error_notification(
            "GitHub Secrets設定エラー",
            message,
        )

        return

    # ========================================
    # 現在日付を日本時間で取得
    # ========================================

    current_date = datetime.now(
        ZoneInfo("Asia/Tokyo")
    ).strftime("%Y年%m月%d日")

    # ========================================
    # Geminiクライアント
    # ========================================

    client = genai.Client(
        http_options=types.HttpOptions(
            api_version="v1beta"
        )
    )

    # ========================================
    # テーマ・切り口を決定
    # ========================================

    theme, angle = get_theme_and_angle()

    # ========================================
    # テーマから対象サービスを取得
    # ========================================

    services = get_target_services(theme)

    log_info(
        f"対象サービス: {services}"
    )

    # ========================================
    # AI知識DBの更新対象を決定
    # ========================================

    target_update_services = get_oldest_update_services(
        services,
        limit=3,
    )

    # 通常更新対象が3件未満の場合のみ、
    # テーマ対象外のサービスから背景更新を1件選ぶ。
    background_service = None

    if len(target_update_services) < 3:
        background_service = get_background_update_service(
            services
        )

    log_info(
        f"DB更新対象: {target_update_services}"
    )

    if len(target_update_services) >= 3:
        log_info(
            "通常更新対象が3件のため、"
            "バックグラウンド更新をスキップします。"
        )
    elif background_service:
        log_info(
            f"バックグラウンド更新対象: {background_service}"
        )

    # 日次クォータ超過を検知した場合、
    # 残りの知識DB更新API呼び出しを停止するためのフラグ。
    daily_quota_exceeded = False

    # ========================================
    # 通常のAI知識DB更新
    # ========================================

    if target_update_services:
        try:
            update_result = fetch_latest_info(
                client,
                target_update_services,
            )

            log_update_result(
                "対象サービスのAI知識DB更新",
                update_result,
            )

        except GeminiDailyQuotaExceeded as e:
            daily_quota_exceeded = True

            log_warning(
                "Gemini APIの日次クォータ超過により、"
                "対象サービスのAI知識DB更新を中断しました。"
            )

            send_error_notification(
                "Gemini API日次クォータ超過",
                str(e),
            )

        except Exception as e:
            log_error(
                f"対象サービスのAI知識DB更新エラー: {e}"
            )

            send_error_notification(
                "AI知識DB更新エラー",
                str(e),
            )

    else:
        log_info(
            "対象サービスのAI知識DBは更新不要です。"
        )

    # ========================================
    # バックグラウンド更新
    # ========================================

    if background_service and daily_quota_exceeded:
        log_warning(
            "日次クォータ超過を検知したため、"
            "バックグラウンド更新を実行しません。"
        )

    elif background_service:
        try:
            background_result = fetch_latest_info(
                client,
                [background_service],
            )

            log_update_result(
                "バックグラウンドAI知識DB更新",
                background_result,
            )

        except GeminiDailyQuotaExceeded as e:
            daily_quota_exceeded = True

            log_warning(
                "Gemini API日次クォータ超過のため、"
                "バックグラウンド更新を中断しました。"
            )

            send_error_notification(
                "Gemini API日次クォータ超過（バックグラウンド更新）",
                str(e),
            )

        except Exception as e:
            log_warning(
                f"バックグラウンドAI知識DB更新エラー: {e}"
            )

            send_error_notification(
                "AI知識DBバックグラウンド更新エラー",
                str(e),
            )

    # ========================================
    # 記事生成前のAI知識DB安全チェック
    # ========================================

    # 更新対象に選ばれたサービスだけでなく、
    # 今回の記事で使用する全サービスを確認する。
    # 通常更新対象が0件の場合も必ず実行する。
    expired_services = [
        service_id
        for service_id in services
        if is_knowledge_too_old(service_id)
    ]

    if expired_services:
        message = (
            "AI知識DBの安全利用期限を超えたため、"
            "記事生成を中止します。\n"
            f"対象サービス: {expired_services}"
        )

        log_error(message)

        send_error_notification(
            "AI知識DBの情報が古すぎます",
            message,
        )

        return

    log_info(
        "AI知識DBは安全利用期限内のため、"
        "記事生成を続行します。"
    )

    # ========================================
    # 記事生成用の知識を取得
    # ========================================

    knowledge = get_article_knowledge(
        services
    )

    # ========================================
    # 過去記事を取得
    # ========================================

    past_articles_text = get_past_articles_text()

    # ========================================
    # 記事生成プロンプト
    # ========================================

    prompt = get_article_prompt(
        theme,
        angle,
        knowledge,
        past_articles_text,
        current_date,
    )

    # ========================================
    # 記事生成
    # ========================================

    try:
        result = generate_article(
            client,
            prompt,
            knowledge,
            past_articles_text,
        )

    except GeminiDailyQuotaExceeded as e:
        log_warning(
            "Gemini APIの日次クォータ超過のため、"
            "記事生成を中止します。"
        )

        send_error_notification(
            "Gemini API日次クォータ超過",
            str(e),
        )

        log_warning(
            "記事が完成していないため、"
            "SNS生成・動画台本生成・LINE送信・"
            "記事履歴保存は行いません。"
        )

        return

    except Exception as e:
        log_error(
            f"記事生成エラー: {e}"
        )

        send_error_notification(
            "記事生成エラー",
            str(e),
        )

        return

    # ========================================
    # 記事生成結果
    # ========================================

    article = result["article"]
    evaluation = result["evaluation"]
    score = result["score"]
    seo_score = result["seo_score"]
    duplicate_result = result["duplicate_result"]
    latest_result = result["latest_result"]

    title = extract_title(article)

    # ========================================
    # 記事生成成功した組み合わせを履歴へ登録
    # ========================================

    try:
        mark_combination_completed(
            theme,
            angle,
        )

        log_info(
            "記事生成成功のため、"
            "テーマ×切り口を履歴へ登録しました。"
        )

    except Exception as e:
        log_error(
            f"組み合わせ履歴保存エラー: {e}"
        )

        send_error_notification(
            "組み合わせ履歴保存エラー",
            str(e),
        )

        raise

    # ========================================
    # X・Threads・Instagram投稿生成
    # ========================================

    try:
        (
            x_post,
            threads_post,
            instagram_post,
        ) = generate_sns_posts(
            client,
            article,
        )

    except GeminiDailyQuotaExceeded as e:
        log_warning(
            "Gemini APIの日次クォータ超過のため、"
            "SNS投稿生成をスキップします。"
        )

        send_error_notification(
            "Gemini API日次クォータ超過（SNS生成）",
            str(e),
        )

        x_post = (
            "※Gemini APIの日次クォータ超過のため、"
            "X投稿は生成できませんでした。"
        )

        threads_post = (
            "※Gemini APIの日次クォータ超過のため、"
            "Threads投稿は生成できませんでした。"
        )

        instagram_post = (
            "※Gemini APIの日次クォータ超過のため、"
            "Instagram投稿は生成できませんでした。"
        )

    except Exception as e:
        log_error(
            f"SNS投稿生成エラー: {e}"
        )

        send_error_notification(
            "SNS投稿生成エラー",
            str(e),
        )

        x_post = "※SNS投稿の生成に失敗しました。"
        threads_post = "※SNS投稿の生成に失敗しました。"
        instagram_post = "※SNS投稿の生成に失敗しました。"

    # ========================================
    # ショート動画台本生成
    # ========================================

    try:
        video_30, video_60 = generate_video_scripts(
            client,
            article,
        )

    except GeminiDailyQuotaExceeded as e:
        log_warning(
            "Gemini APIの日次クォータ超過のため、"
            "ショート動画台本生成をスキップします。"
        )

        send_error_notification(
            "Gemini API日次クォータ超過（動画台本生成）",
            str(e),
        )

        video_30 = (
            "※Gemini APIの日次クォータ超過のため、"
            "30秒動画台本は生成できませんでした。"
        )

        video_60 = (
            "※Gemini APIの日次クォータ超過のため、"
            "60秒動画台本は生成できませんでした。"
        )

    except Exception as e:
        log_error(
            f"ショート動画台本生成エラー: {e}"
        )

        send_error_notification(
            "ショート動画台本生成エラー",
            str(e),
        )

        video_30 = "※30秒動画台本の生成に失敗しました。"
        video_60 = "※60秒動画台本の生成に失敗しました。"

    # ========================================
    # 品質ステータス
    # ========================================

    status = (
        "✅ 全品質基準クリア"
        if (
            score >= MIN_SCORE
            and seo_score >= MIN_SEO_SCORE
            and duplicate_result == "OK"
            and latest_result == "OK"
        )
        else "⚠️ 品質基準未達"
    )

    evaluation = evaluation.strip()
    x_post = x_post.strip()
    threads_post = threads_post.strip()
    instagram_post = instagram_post.strip()
    video_30 = video_30.strip()
    video_60 = video_60.strip()

    # ========================================
    # メール本文作成
    # ========================================

    email_markdown = f"""# note記事

{article}

---

# AI評価

{evaluation}

---

# X投稿

{x_post}

---

# Threads投稿

{threads_post}

---

# Instagram投稿

{instagram_post}

---

# 30秒ショート動画台本

{video_30}

---

# 60秒ショート動画台本

{video_60}
"""

    email_body = markdown.markdown(
        email_markdown,
        extensions=[
            "extra",
        ],
    )

    email_body = email_body.replace(
        "https://note.com/shin_chan_ai/n/n7bec364e6cd2",
        '<a href="https://note.com/shin_chan_ai/n/n7bec364e6cd2">https://note.com/shin_chan_ai/n/n7bec364e6cd2</a>',
    )

    # ========================================
    # 生成コンテンツ保存
    # ========================================

    try:
        save_dir = save_generated_contents(
            article=article,
            x_post=x_post,
            threads_post=threads_post,
            instagram_post=instagram_post,
            video_30=video_30,
            video_60=video_60,
        )

        log_info(
            f"生成コンテンツを保存しました: {save_dir}"
        )

    except Exception as e:
        log_error(
            f"生成コンテンツ保存エラー: {e}"
        )

        send_error_notification(
            "生成コンテンツ保存エラー",
            str(e),
        )

        raise

    # ========================================
    # 記事履歴保存
    # ========================================

    try:
        save_article(
            title=extract_title(article),
            theme=theme,
            angle=angle,
            article=article,
        )

        log_info(
            "記事履歴を保存しました。"
        )

    except Exception as e:
        log_error(
            f"記事履歴保存エラー: {e}"
        )

        send_error_notification(
            "記事履歴保存エラー",
            str(e),
        )

        raise

    # ========================================
    # LINE 完成通知
    # ========================================

    try:
        notification_message = f"""✅【Note AI Agent】

記事の生成が完了しました。

タイトル：
{title}

生成日時：
{datetime.now(
    ZoneInfo("Asia/Tokyo")
).strftime("%Y年%m月%d日 %H:%M:%S")}
"""

        send_line_messages(
            [
                create_text_message(
                    notification_message
                )
            ]
        )

        log_info(
            "記事完成通知をLINEへ送信しました。"
        )

    except Exception as e:
        log_error(
            f"LINE完成通知エラー: {e}"
        )

        send_error_notification(
            "LINE完成通知エラー",
            str(e),
        )

    # ========================================
    # メール送信
    # ========================================

    try:
        send_email(
            subject=f"Note AI Agent｜記事生成完了｜{title}",
            body=email_body,
        )

        log_info(
            "生成コンテンツをメールへ送信しました。"
        )

    except Exception as e:
        log_error(
            f"メール送信エラー: {e}"
        )

        send_error_notification(
            "メール送信エラー",
            str(e),
        )

        raise


if __name__ == "__main__":
    generate_and_send()