import re
import time

from quality_checker import quality_check
from rewrite import rewrite_article

from utils.gemini_client import (
    call_gemini,
    GeminiDailyQuotaExceeded,
    GeminiServiceUnavailable,
)
from utils.evaluation_parser import parse_evaluation
from utils.logger import (
    log_info,
    log_warning,
    log_error,
)

from config import (
    MIN_SCORE,
    MIN_SEO_SCORE,
    MAX_REWRITE,
    MAX_RETRY,
    EVALUATION_RETRY_WAIT,
    GEMINI_RETRY_WAIT,
    MAX_ARTICLE_LENGTH,
    GEMINI_MODEL_ARTICLE,
)


def extract_title(article):
    """
    記事本文から「タイトル：」のタイトルを抽出する。

    「タイトル:」と「タイトル：」の両方に対応する。
    """

    match = re.search(
        r"^タイトル[:：]\s*(.+)$",
        article,
        re.MULTILINE,
    )

    if not match:
        raise ValueError(
            "記事内にタイトルが見つかりません。"
        )

    return match.group(1).strip()


def remove_before_title(article):
    """
    「タイトル：」より前にある余計な文章を削除する。
    """

    title_match = re.search(
        r"^タイトル[:：]",
        article,
        re.MULTILINE,
    )

    if not title_match:
        raise ValueError(
            "記事内にタイトルが見つかりません。"
        )

    return article[title_match.start():].strip()


def evaluate_article(
    client,
    article,
    past_articles_text,
    knowledge,
):
    """
    記事を評価し、スコアと判定結果を返す。

    SCORE / SEO / DUPLICATE / LATESTのいずれかが
    正しく取得できない場合は、MAX_RETRY回まで評価のみ再実行する。
    0点は有効な評価値として扱う。
    """

    last_evaluation = None

    for attempt in range(MAX_RETRY):

        evaluation = quality_check(
            client,
            article,
            past_articles_text,
            knowledge,
        )

        result = parse_evaluation(
            evaluation
        )

        score = result["score"]
        seo_score = result["seo_score"]
        duplicate_result = result["duplicate"]
        latest_result = result["latest"]

        evaluation_is_valid = (
            score is not None
            and seo_score is not None
            and duplicate_result in ("OK", "NG")
            and latest_result in ("OK", "NG")
        )

        if evaluation_is_valid:
            return (
                evaluation,
                score,
                seo_score,
                duplicate_result,
                latest_result,
            )

        last_evaluation = evaluation

        log_warning(
            "評価結果の形式が不正、または必要な項目が不足しています。"
            "評価のみ再実行します。"
        )

        if attempt < MAX_RETRY - 1:
            time.sleep(
                EVALUATION_RETRY_WAIT
            )

    raise ValueError(
        "評価結果から必要な項目を取得できませんでした。"
        f" 最終評価結果: {last_evaluation}"
    )


def generate_article(
    client,
    prompt,
    knowledge,
    past_articles_text,
):

    last_error = None

    for attempt in range(MAX_RETRY):

        try:

            response = call_gemini(
                client,
                model=GEMINI_MODEL_ARTICLE,
                contents=prompt,
                operation="article_generation",
            )

            generated_text = response.text

            if not isinstance(generated_text, str) or not generated_text.strip():
                raise ValueError(
                    "記事生成結果が空です。"
                )

            article = generated_text

            # 「タイトル：」より前の余計な文章を除去
            article = remove_before_title(article)

            # タイトル抽出・存在チェック
            extract_title(article)

            # 文字数チェック
            if len(article) < 2000:
                raise ValueError(
                    f"記事文字数不足: {len(article)}文字"
                )

            if len(article) > MAX_ARTICLE_LENGTH:
                raise ValueError(
                    f"記事文字数超過: {len(article)}文字"
                )

            # ========================================
            # 初回評価
            # ========================================

            (
                evaluation,
                score,
                seo_score,
                duplicate_result,
                latest_result,
            ) = evaluate_article(
                client,
                article,
                past_articles_text,
                knowledge,
            )

            log_info(
                f"記事スコア：{score}\n{evaluation}"
            )

            log_info(
                f"品質スコア：{score}"
            )

            log_info(
                f"SEOスコア：{seo_score}"
            )

            # ========================================
            # リライト
            # ========================================

            rewrite_attempts = 0

            for rewrite in range(MAX_REWRITE):

                if (
                    score >= MIN_SCORE
                    and seo_score >= MIN_SEO_SCORE
                    and duplicate_result == "OK"
                    and latest_result == "OK"
                ):
                    log_info(
                        "すべての品質基準をクリアしました。"
                    )
                    break

                log_warning(
                    f"{rewrite + 1}回目のリライトを開始します。"
                )

                result = parse_evaluation(
                    evaluation
                )

                rewrite_prompt = result["improvements"]

                if not rewrite_prompt.strip():
                    # スコアや判定が基準未達なのに改善指示が空の場合は、
                    # 評価結果を根拠に該当箇所だけを最小限修正する。
                    rewrite_prompt = (
                        "【評価結果】\n"
                        f"{evaluation}\n\n"
                        "【修正指示】\n"
                        "評価結果で基準未達となっている項目を確認し、"
                        "根拠のある問題だけを記事の該当箇所で最小限修正してください。"
                        "問題がない箇所は変更しないでください。"
                    )

                rewrite_attempts += 1

                article = rewrite_article(
                    client,
                    article,
                    knowledge,
                    rewrite_prompt,
                )

                if not isinstance(article, str) or not article.strip():
                    raise ValueError(
                        "リライト結果が空です。"
                    )

                # リライト後の記事から余計な文章を除去
                article = remove_before_title(
                    article
                )

                # タイトル抽出・存在チェック
                extract_title(article)

                # ====================================
                # リライト後の文字数チェック
                # ====================================

                if len(article) < 2000:
                    raise ValueError(
                        f"リライト後の記事が短すぎます: "
                        f"{len(article)}文字"
                    )

                if len(article) > MAX_ARTICLE_LENGTH:
                    raise ValueError(
                        f"リライト後の記事が最大文字数を超えています: "
                        f"{len(article)}文字"
                    )

                # ====================================
                # リライト後の再評価
                # ====================================

                (
                    evaluation,
                    score,
                    seo_score,
                    duplicate_result,
                    latest_result,
                ) = evaluate_article(
                    client,
                    article,
                    past_articles_text,
                    knowledge,
                )

                log_info(
                    f"リライト後スコア：{score}\n{evaluation}"
                )

                log_info(
                    f"品質スコア：{score}"
                )

                log_info(
                    f"SEOスコア：{seo_score}"
                )

                # 改善点がなく、重複・最新情報にも問題がない場合
                if (
                    re.search(
                        r"改善点\s*[:：]?\s*なし",
                        evaluation,
                    )
                    and duplicate_result == "OK"
                    and latest_result == "OK"
                ):
                    log_info(
                        "再評価で追加の改善指示がなく、重複・最新情報にも問題がないためリライトを終了します。"
                    )
                    break

                # すべての品質基準をクリア
                if (
                    score >= MIN_SCORE
                    and seo_score >= MIN_SEO_SCORE
                    and duplicate_result == "OK"
                    and latest_result == "OK"
                ):
                    log_info(
                        "すべての品質基準をクリアしました。"
                    )
                    break

            # ========================================
            # 最終品質チェック
            # ========================================

            if score < MIN_SCORE:
                if rewrite_attempts >= MAX_REWRITE:
                    log_warning(
                        f"リライトを最大{MAX_REWRITE}回実行しましたが、品質基準に届きませんでした。"
                    )
                else:
                    log_warning(
                        f"品質基準未達のためリライトを終了しました（実行回数: {rewrite_attempts}回）。"
                    )

            if seo_score < MIN_SEO_SCORE:
                if rewrite_attempts >= MAX_REWRITE:
                    log_warning(
                        f"リライトを最大{MAX_REWRITE}回実行しましたが、SEO基準に届きませんでした。"
                    )
                else:
                    log_warning(
                        f"SEO基準未達のためリライトを終了しました（実行回数: {rewrite_attempts}回）。"
                    )

            if duplicate_result != "OK":
                log_warning(
                    "最終記事が過去記事との重複基準を満たしていません。"
                )

            if latest_result != "OK":
                log_warning(
                    "最終記事が最新情報基準を満たしていません。"
                )

            if len(article) < 2000:
                raise ValueError(
                    f"最終記事が短すぎます: "
                    f"{len(article)}文字"
                )

            if len(article) > MAX_ARTICLE_LENGTH:
                raise ValueError(
                    f"最終記事が最大文字数を超えています: "
                    f"{len(article)}文字"
                )

            return {
                "article": article,
                "evaluation": evaluation,
                "score": score,
                "seo_score": seo_score,
                "duplicate_result": duplicate_result,
                "latest_result": latest_result,
            }

        except (GeminiDailyQuotaExceeded, GeminiServiceUnavailable):
            # API共通処理で停止判定済み。外側の再試行で呼び出しを重複させない。
            raise

        except Exception as e:

            last_error = e

            log_error(
                f"Geminiエラー（{attempt + 1}回目）：{e}"
            )

            if attempt == MAX_RETRY - 1:
                raise

            log_warning(
                f"{GEMINI_RETRY_WAIT}秒後に再試行します..."
            )

            time.sleep(
                GEMINI_RETRY_WAIT
            )

    raise RuntimeError(
        f"記事生成に失敗しました: {last_error}"
    )