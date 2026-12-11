import json
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from config import (
    MAX_RETRY,
    GEMINI_RETRY_WAIT,
    GEMINI_DAILY_QUOTA_MARKERS,
)

from utils.logger import log_warning


class GeminiDailyQuotaExceeded(Exception):
    """Gemini APIの日次クォータ超過。"""

    pass


RETRY_ERRORS = (
    "429",
    "RESOURCE_EXHAUSTED",
    "503",
    "UNAVAILABLE",
    "DEADLINE_EXCEEDED",
    "Gemini returned empty response",
    "RemoteProtocolError",
    "Server disconnected without sending a response",
)


def _error_context(exception):
    """
    SDK例外から判定に使える情報を可能な範囲で集める。

    google-genaiのAPIErrorでは、code / status / message / details
    などが保持されるため、str(exception)だけに依存しない。
    """

    parts = [str(exception)]

    for attribute in (
        "code",
        "status",
        "message",
        "details",
    ):
        value = getattr(exception, attribute, None)

        if value is None:
            continue

        if isinstance(value, (dict, list, tuple)):
            try:
                value = json.dumps(
                    value,
                    ensure_ascii=False,
                    default=str,
                )
            except (TypeError, ValueError):
                value = str(value)

        parts.append(str(value))

    # 重複を除いて読みやすくする。
    unique_parts = []
    seen = set()

    for part in parts:
        if part and part not in seen:
            unique_parts.append(part)
            seen.add(part)

    return " | ".join(unique_parts)


def _is_daily_quota_error(error_context):
    """
    日次クォータを示す具体的な識別子がある場合だけTrueを返す。

    429やRESOURCE_EXHAUSTEDだけでは、分間制限・同時実行数制限などと
    区別できないため日次クォータとは判定しない。
    """

    normalized = error_context.lower()

    return any(
        marker.lower() in normalized
        for marker in GEMINI_DAILY_QUOTA_MARKERS
    )


def _retry_delay(exception, base_wait, attempt):
    """
    Retry-Afterヘッダーがあれば優先する。
    なければ指数バックオフ（base_wait, 2*base_wait, 4*base_wait...）。
    """

    response = getattr(exception, "response", None)
    headers = getattr(response, "headers", None)

    if headers:
        retry_after = None

        try:
            retry_after = headers.get("Retry-After")
        except Exception:
            retry_after = None

        if retry_after:
            try:
                return max(0, float(retry_after))
            except (TypeError, ValueError):
                try:
                    retry_time = parsedate_to_datetime(
                        retry_after
                    )

                    if retry_time.tzinfo is None:
                        retry_time = retry_time.replace(
                            tzinfo=timezone.utc
                        )

                    seconds = (
                        retry_time - datetime.now(timezone.utc)
                    ).total_seconds()

                    return max(0, seconds)

                except (TypeError, ValueError, OverflowError):
                    pass

    return max(0, base_wait) * (2 ** attempt)


def call_gemini(
    client,
    *,
    model,
    contents,
    config=None,
    max_retry=MAX_RETRY,
    wait=GEMINI_RETRY_WAIT,
):
    """
    Gemini API共通呼び出し。

    ・日次クォータ超過：詳細をログに出し、即時専用例外を発生
    ・429 / RESOURCE_EXHAUSTED：日次上限と断定せずリトライ
    ・503 / UNAVAILABLE / 一時的な通信エラー：リトライ
    ・その他のエラー：そのまま送出
    """

    try:
        retry_limit = max(1, int(max_retry))
    except (TypeError, ValueError):
        retry_limit = max(1, MAX_RETRY)

    for attempt in range(retry_limit):
        try:
            response = client.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )

            if not getattr(response, "text", None):
                raise Exception(
                    "Gemini returned empty response"
                )

            return response

        except GeminiDailyQuotaExceeded:
            raise

        except Exception as e:
            error_context = _error_context(e)

            # --------------------------------
            # 日次クォータ超過
            # --------------------------------
            if _is_daily_quota_error(error_context):
                log_warning(
                    "Gemini APIの日次クォータを超過しました。"
                    "リトライせず処理を終了します。"
                )
                log_warning(
                    f"Gemini APIエラー詳細: {error_context}"
                )
                raise GeminiDailyQuotaExceeded(
                    error_context
                ) from e

            # --------------------------------
            # リトライ対象か判定
            # --------------------------------
            retry = any(
                keyword.lower() in error_context.lower()
                for keyword in RETRY_ERRORS
            )

            if not retry:
                raise

            log_warning(
                f"Gemini APIリトライ "
                f"({attempt + 1}/{retry_limit}) : {error_context}"
            )

            if attempt == retry_limit - 1:
                raise

            delay = _retry_delay(
                e,
                wait,
                attempt,
            )

            log_warning(
                f"{delay:.1f}秒待機します..."
            )

            time.sleep(delay)