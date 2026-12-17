import json
import time

from config import MAX_RETRY
from config import GEMINI_RETRY_WAIT

from utils.logger import log_warning, log_info


class GeminiDailyQuotaExceeded(Exception):
    """Gemini APIの日次クォータ超過"""
    pass


class GeminiServiceUnavailable(Exception):
    """503が規定回数続いたため、今回の実行中はGemini APIを停止した状態。"""
    pass


# 503が連続した場合、同じPythonプロセス内の後続処理からAPIを呼ばない。
_gemini_service_unavailable = False
_gemini_service_unavailable_reason = None


def is_gemini_service_unavailable():
    return _gemini_service_unavailable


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
    エラー情報に日次制限を示す明示的な文字列が含まれるか判定する。

    "You exceeded your current quota" やHTTP 429だけでは、
    日次制限・RPM・TPMを区別できないため日次扱いしない。
    日次を示すquota metric等が確認できた場合だけTrueを返す。
    """

    normalized = error_text.lower()

    return any(
        marker.lower() in normalized
        for marker in DAILY_QUOTA_ERRORS
    )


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
    operation="unknown",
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

    global _gemini_service_unavailable
    global _gemini_service_unavailable_reason

    if _gemini_service_unavailable:
        raise GeminiServiceUnavailable(
            _gemini_service_unavailable_reason
            or "Gemini APIは503連続発生により今回の実行中は停止しています。"
        )

    if max_retry < 1:
        raise ValueError(
            "max_retryは1以上に設定してください。"
        )

    # 生成APIを呼ぶ前に入力トークン数を計測する。
    # count_tokensの失敗で本来の生成処理を止めない。
    input_tokens = None
    try:
        token_result = client.models.count_tokens(
            model=model,
            contents=contents,
        )
        input_tokens = getattr(token_result, "total_tokens", None)
        if input_tokens is None:
            input_tokens = getattr(token_result, "totalTokens", None)

        if input_tokens is not None:
            log_info(
                f"[Token計測] operation={operation} model={model} "
                f"input_tokens={input_tokens}"
            )
        else:
            log_warning(
                f"[Token計測] operation={operation} model={model} "
                "count_tokensの応答にトークン数がありません。"
            )
    except Exception as token_error:
        log_warning(
            f"[Token計測失敗] operation={operation} model={model} "
            f"error={token_error}。生成処理は継続します。"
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

            # API応答のusage_metadataに含まれる実測値も記録する。
            usage = getattr(response, "usage_metadata", None)
            actual_input_tokens = getattr(
                usage,
                "prompt_token_count",
                None,
            ) if usage is not None else None

            if actual_input_tokens is None and usage is not None:
                actual_input_tokens = getattr(
                    usage,
                    "promptTokenCount",
                    None,
                )

            if actual_input_tokens is not None:
                log_info(
                    f"[Token実測] operation={operation} model={model} "
                    f"prompt_tokens={actual_input_tokens}"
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
            # 503 UNAVAILABLE
            # --------------------------------

            normalized_error = error.lower()
            is_503_error = (
                "503" in normalized_error
                or "unavailable" in normalized_error
            )

            if is_503_error:
                if attempt == max_retry - 1:
                    _gemini_service_unavailable = True
                    _gemini_service_unavailable_reason = (
                        f"Gemini APIで503 UNAVAILABLEが{max_retry}回続いたため、"
                        "今回のGitHub Actions実行中はGemini APIの呼び出しを停止しました。"
                        f" 最終エラー: {error}"
                    )
                    log_warning(
                        "Gemini APIの503が規定回数続きました。"
                        "今回の実行中は以後のGemini API呼び出しを停止します。"
                    )
                    raise GeminiServiceUnavailable(
                        _gemini_service_unavailable_reason
                    ) from e

                retry_wait = 30 if attempt == 0 else 60
                log_warning(
                    f"Gemini API 503リトライ "
                    f"({attempt + 1}/{max_retry}) : {error}"
                )
                log_warning(
                    f"503の一時的な高負荷を考慮し、{retry_wait}秒待機します..."
                )
                time.sleep(retry_wait)
                continue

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