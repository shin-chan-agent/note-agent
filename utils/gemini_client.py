import json
import re
import time

from config import MAX_RETRY
from config import GEMINI_RETRY_WAIT

from utils.logger import log_warning


class GeminiDailyQuotaExceeded(Exception):
    """Gemini APIの日次クォータ超過"""
    pass


RETRY_ERRORS = (
    "429",
    "RESOURCE_EXHAUSTED",
    "503",
    "UNAVAILABLE",
    "Gemini returned empty response",
    "RemoteProtocolError",
    "Server disconnected without sending a response",
)


# 「日次」であることを示す表現だけを判定する。
# 単なる "429" は日次扱いしない。
# "You exceeded your current quota" は、分・秒単位の制限や
# 短いretryDelayが明示されていない場合に限り日次扱いする。
DAILY_QUOTA_ERRORS = (
    "perday",
    "per_day",
    "per day",
    "dailyquota",
    "daily quota",
    "quota per day",
    "requestsperday",
    "requests_per_day",
    "requests per day",
    "generate_content_free_tier_requests",
)


def _get_error_text(error):
    """
    例外の文字列に加え、Google GenAI例外が持つ属性も確認する。
    SDKのバージョンによって属性構成が異なるため、
    存在する属性だけを安全に文字列化する。
    """

    parts = [str(error)]

    for attribute in (
        "code",
        "status",
        "message",
        "details",
        "response",
    ):
        value = getattr(error, attribute, None)

        if value is not None:
            parts.append(str(value))

    return " ".join(parts)


def _safe_diagnostic_value(value):
    """
    APIエラーの診断情報をログ出力用の文字列へ変換する。
    SDKオブジェクトやprotobufなども安全に文字列化する。
    """

    if value is None:
        return "なし"

    if isinstance(value, (dict, list, tuple)):
        try:
            return json.dumps(
                value,
                ensure_ascii=False,
                default=str,
            )
        except Exception:
            pass

    return str(value)


def _log_api_error_diagnostics(error, *, model, config):
    """
    429 / RESOURCE_EXHAUSTED発生時の詳細を記録する。
    プロンプト本文やAPIキーなどの認証情報は記録しない。
    """

    error_text = _get_error_text(error)
    normalized = error_text.lower()

    if "429" not in normalized and "resource_exhausted" not in normalized:
        return

    details = getattr(error, "details", None)
    response = getattr(error, "response", None)

    # Search groundingの利用有無を確認する。
    tools = getattr(config, "tools", None) if config is not None else None
    google_search_enabled = False

    if tools:
        for tool in tools:
            if getattr(tool, "google_search", None) is not None:
                google_search_enabled = True
                break

    diagnostic_parts = [
        "Gemini API 429診断情報",
        f"model={model}",
        f"exception_type={type(error).__name__}",
        f"code={_safe_diagnostic_value(getattr(error, 'code', None))}",
        f"status={_safe_diagnostic_value(getattr(error, 'status', None))}",
        f"google_search_enabled={google_search_enabled}",
        f"quota_details={_safe_diagnostic_value(details)}",
        f"response_details={_safe_diagnostic_value(response)}",
        f"error_message={str(error)}",
    ]

    log_warning("\n".join(diagnostic_parts))


def _is_daily_quota_error(error_text):
    """
    エラー情報に日次制限を示す文字列が含まれるか判定する。

    PerDayなどの明示的な日次情報を優先する。
    "You exceeded your current quota"だけの場合は、
    短いretryDelayや分・秒単位の制限情報がなければ
    日次クォータ超過として扱う。
    """

    normalized = error_text.lower()

    if any(
        marker.lower() in normalized
        for marker in DAILY_QUOTA_ERRORS
    ):
        return True

    generic_quota_message = (
        "you exceeded your current quota"
        in normalized
    )

    if not generic_quota_message:
        return False

    # 分・秒単位の制限であることが明示されている場合は、
    # 日次クォータではなく一時的な制限としてリトライする。
    short_window_markers = (
        "perminute",
        "per_minute",
        "per minute",
        "persecond",
        "per_second",
        "per second",
        "requestsperminute",
        "requests_per_minute",
    )

    if any(
        marker in normalized
        for marker in short_window_markers
    ):
        return False

    # retryDelay / retry in が1時間未満なら一時的な制限とみなす。
    retry_match = re.search(
        r"(?:retry\s*(?:in|after)|retrydelay[^0-9]{0,12})"
        r"\s*(\d+(?:\.\d+)?)\s*"
        r"(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)",
        normalized,
    )

    if retry_match:
        amount = float(retry_match.group(1))
        unit = retry_match.group(2)

        if unit.startswith("s"):
            retry_seconds = amount
        elif unit.startswith("m"):
            retry_seconds = amount * 60
        else:
            retry_seconds = amount * 3600

        return retry_seconds >= 3600

    return True


def _is_retryable_error(error_text):
    """
    一時的なAPIエラーか判定する。
    """

    normalized = error_text.lower()

    return any(
        marker.lower() in normalized
        for marker in RETRY_ERRORS
    )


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

    429 RESOURCE_EXHAUSTED、503 UNAVAILABLE、
    空レスポンスなどの一時的なエラーを自動リトライする。

    日次クォータ超過の場合はリトライせず、
    GeminiDailyQuotaExceededを発生させる。

    日次制限と確認できない429は、分単位などの一時的な
    制限の可能性があるため、通常のリトライ対象として扱う。
    """

    if max_retry < 1:
        raise ValueError(
            "max_retryは1以上に設定してください。"
        )

    for attempt in range(max_retry):

        try:

            response = client.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )

            response_text = getattr(
                response,
                "text",
                None,
            )

            if not isinstance(response_text, str) or not response_text.strip():
                raise Exception(
                    "Gemini returned empty response"
                )

            return response

        except GeminiDailyQuotaExceeded:
            raise

        except Exception as e:

            error = _get_error_text(e)

            # 429の詳細を記録し、日次・分単位・Search grounding等を
            # 次回のログから判別できるようにする。
            _log_api_error_diagnostics(
                e,
                model=model,
                config=config,
            )

            # --------------------------------
            # 日次クォータ超過
            # --------------------------------

            if _is_daily_quota_error(error):

                log_warning(
                    "Gemini APIの日次クォータを超過しました。"
                    "リトライせず処理を終了します。"
                )

                raise GeminiDailyQuotaExceeded(error) from e

            # --------------------------------
            # リトライ対象か判定
            # --------------------------------

            if not _is_retryable_error(error):
                raise

            log_warning(
                f"Gemini APIリトライ "
                f"({attempt + 1}/{max_retry}) : {error}"
            )

            if attempt == max_retry - 1:
                raise

            log_warning(
                f"{wait}秒待機します..."
            )

            time.sleep(wait)