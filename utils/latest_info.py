from datetime import datetime
from zoneinfo import ZoneInfo
from html.parser import HTMLParser
from urllib.parse import urlparse

import requests

from utils.logger import (
    log_info,
    log_error,
    log_warning,
)

from config import (
    AI_SERVICES,
    GEMINI_MODEL_LATEST,
)

from utils.gemini_client import (
    call_gemini,
    GeminiDailyQuotaExceeded,
    GeminiServiceUnavailable,
)

from utils.json_parser import parse_json

from utils.knowledge_manager import (
    merge_service,
    needs_update,
    needs_retry,
    mark_update_failed,
)


class OfficialPageTextParser(HTMLParser):
    """HTMLから本文テキストを抽出する簡易パーサー。"""

    SKIP_TAGS = {
        "script", "style", "noscript", "svg", "iframe",
        "nav", "footer", "header", "aside",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag.lower() in self.SKIP_TAGS:
            self.skip_depth += 1

    def handle_endtag(self, tag):
        if tag.lower() in self.SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        if not self.skip_depth:
            text = " ".join(data.split())
            if text:
                self.parts.append(text)


def _is_official_url(url, allowed_domains):
    """取得後のURLが設定済み公式ドメイン内か確認する。"""

    host = (urlparse(url).hostname or "").lower()

    return any(
        host == domain.lower()
        or host.endswith("." + domain.lower())
        for domain in allowed_domains
    )


def fetch_official_sources(service):
    """設定された公式ページだけを取得する。403等の場合は公式URLの代替候補を試す。"""

    sources = []
    allowed_domains = service.get("official_domains", [])

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;"
            "q=0.9,image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": "ja-JP,ja;q=0.9,en-US;q=0.8,en;q=0.7",
        "Cache-Control": "no-cache",
    }

    for source in service.get("official_sources", []):
        name = source.get("name", source.get("url", ""))
        urls = [source.get("url", "")] + source.get("fallback_urls", [])
        fetched = False

        for url in urls:
            if not url:
                continue

            try:
                response = requests.get(
                    url,
                    headers=headers,
                    timeout=25,
                )
                response.raise_for_status()

                if not _is_official_url(response.url, allowed_domains):
                    log_error(
                        f"公式ドメイン外へのリダイレクトを検出: "
                        f"{name} / {response.url}"
                    )
                    continue

                parser = OfficialPageTextParser()
                parser.feed(response.text)
                page_text = "\n".join(parser.parts)

                if len(page_text) < 200:
                    log_warning(
                        f"公式ページから十分な本文を取得できません: "
                        f"{name} / {response.url}"
                    )
                    continue

                sources.append({
                    "name": name,
                    "url": response.url,
                    "text": page_text[:10000],
                    "fetched_at": datetime.now(
                        ZoneInfo("Asia/Tokyo")
                    ).isoformat(timespec="seconds"),
                })

                log_info(
                    f"公式情報を取得: {name} ({len(page_text)}文字)"
                )
                fetched = True
                break

            except requests.RequestException as e:
                log_warning(
                    f"公式ページ取得失敗: {name} / {url} / {e}"
                )
            except Exception as e:
                log_warning(
                    f"公式ページ解析失敗: {name} / {url} / {e}"
                )

        if not fetched and len(urls) > 1:
            log_warning(
                f"公式ページの代替URLも含め取得できませんでした: {name}"
            )

    if not sources:
        raise RuntimeError(
            f"公式情報を1件も取得できませんでした: {service['name']}"
        )

    return sources


def create_prompt(service, sources):
    """取得済みの公式ページ本文だけを使う情報整理プロンプト。"""

    source_text = "\n\n".join(
        f"【公式情報源{i}】\n"
        f"名称: {source['name']}\n"
        f"URL: {source['url']}\n"
        f"取得日時: {source['fetched_at']}\n"
        f"本文:\n{source['text']}"
        for i, source in enumerate(sources, start=1)
    )

    return f"""
あなたはAIサービスの公式情報を整理する専門家です。

対象サービス: {service['name']}

以下に提示する公式ページの取得済み本文だけを根拠に、AI知識DB用JSONを作成してください。
Google検索、外部サイト、学習済み知識、推測による情報補完は禁止です。

【情報の取り扱い】
・提示した公式ページに明記されている事実だけを採用してください。
・本文に根拠がないモデル名、料金、機能、提供状況は追加しないでください。
・モデル一覧や料金表がページにない場合、網羅したふりをせず、確認できた項目だけを出力してください。
・公開予定・提供予定の情報は、現在利用可能な情報として扱わないでください。
・statusは available / deprecated / discontinued のいずれかを使用してください。
・状態を公式本文から判断できない項目は出力しないでください。
・sourcesには、実際に提示されたURLだけを記載してください。
・sourcesのverified_atには、各情報源の取得日（YYYY-MM-DD）を設定してください。
・日付や価格を本文から確認できない場合は推測せずnullまたは空配列にしてください。
・同じ項目の重複登録を避けてください。

【取得済み公式情報】
{source_text}

【出力】
JSONのみ。Markdown、コードブロック、説明、コメントは禁止。

JSON構造:
{{
  "name": "",
  "status": "available",
  "last_verified": "",
  "updated_at": "",
  "sources": [
    {{"name": "", "url": "", "verified_at": ""}}
  ],
  "models": [
    {{"id": "", "name": "", "aliases": [], "status": "available", "effective_date": null, "last_updated": null, "description": "", "modalities": [], "api_available": null}}
  ],
  "plans": [
    {{"id": "", "name": "", "aliases": [], "status": "available", "effective_date": null, "last_updated": null, "billing": "", "description": "", "pricing": [{{"name": "", "unit": "", "price": "", "currency": ""}}]}}
  ],
  "features": [
    {{"id": "", "name": "", "aliases": [], "status": "available", "effective_date": null, "last_updated": null, "description": "", "category": ""}}
  ],
  "limitations": [
    {{"id": "", "name": "", "status": "available", "last_updated": null, "description": "", "category": ""}}
  ],
  "notes": [
    {{"id": "", "title": "", "category": "", "status": "available", "description": "", "last_updated": null}}
  ]
}}
"""


def validate_service_data(service_data, service_id):
    """
    最新情報JSONの基本構造と各項目の形式を確認する。

    不完全なデータやIDのない項目をAI知識DBへ保存すると、
    既存データの欠落判定・discontinued判定を誤る可能性があるため、
    保存前に検証する。
    """

    if not isinstance(service_data, dict):
        log_error(
            f"最新情報JSONがdictではありません: {service_id}"
        )
        return False

    name = service_data.get("name")

    if not isinstance(name, str) or not name.strip():
        log_error(
            f"最新情報JSONのnameが不正です: {service_id}"
        )
        return False

    list_fields = [
        "models",
        "plans",
        "features",
        "limitations",
        "notes",
    ]

    for field in list_fields:

        items = service_data.get(field)

        if not isinstance(items, list):
            log_error(
                f"最新情報JSONの{field}が"
                f"リストではありません: {service_id}"
            )
            return False

        for index, item in enumerate(items):

            if not isinstance(item, dict):
                log_error(
                    f"最新情報JSONの{field}[{index}]が"
                    f"オブジェクトではありません: {service_id}"
                )
                return False

            item_id = item.get("id")

            if not isinstance(item_id, str) or not item_id.strip():
                log_error(
                    f"最新情報JSONの{field}[{index}]に"
                    f"有効なidがありません: {service_id}"
                )
                return False

            status = item.get("status")

            if status is not None and status not in (
                "available",
                "deprecated",
                "discontinued",
            ):
                log_error(
                    f"最新情報JSONの{field}[{index}]の"
                    f"statusが不正です: {service_id} / {status}"
                )
                return False

    sources = service_data.get(
        "sources",
        [],
    )

    if not isinstance(sources, list):
        log_error(
            f"最新情報JSONのsourcesが"
            f"リストではありません: {service_id}"
        )
        return False

    if not sources:
        log_error(
            f"公式情報源がsourcesに含まれていません: {service_id}"
        )
        return False

    for index, source in enumerate(sources):

        if not isinstance(source, dict):
            log_error(
                f"最新情報JSONのsources[{index}]が"
                f"オブジェクトではありません: {service_id}"
            )
            return False

        if not source.get("url"):
            log_error(
                f"sources[{index}]にURLがありません: {service_id}"
            )
            return False

    return True


def fetch_service_info(client, service_id):
    """公式ページを取得し、GeminiでDB形式へ整理する。"""

    service = AI_SERVICES[service_id]
    official_sources = fetch_official_sources(service)
    prompt = create_prompt(service, official_sources)

    # Google Search groundingは使用しない。
    response = call_gemini(
        client,
        model=GEMINI_MODEL_LATEST,
        contents=prompt,
        operation="knowledge_update",
    )

    if not response.text:
        raise Exception(
            f"Gemini response is empty: {service_id}"
        )

    with open(
        "gemini_response.txt",
        "w",
        encoding="utf-8"
    ) as f:
        f.write(response.text)

    try:
        service_data = parse_json(response.text)

    except Exception as e:
        log_error(
            f"JSON解析失敗: {service_id}"
        )
        log_error(str(e))
        return None

    if not validate_service_data(
        service_data,
        service_id,
    ):
        return None

    # Geminiが提示されたもの以外のURLを返していないか確認する。
    allowed_urls = {
        source["url"]
        for source in official_sources
    }

    for source in service_data.get("sources", []):
        if source.get("url") not in allowed_urls:
            log_error(
                f"未取得の情報源URLが含まれています: {service_id} / {source.get('url')}"
            )
            return None

    # sourcesは実際に取得した公式情報源に限定する。
    fetched_at_by_url = {
        source["url"]: source["fetched_at"][:10]
        for source in official_sources
    }

    service_data["sources"] = [
        {
            "name": source.get("name", ""),
            "url": source["url"],
            "verified_at": fetched_at_by_url[source["url"]],
        }
        for source in service_data.get("sources", [])
    ][:5]

    if not service_data["sources"]:
        log_error(
            f"取得済み公式情報源がJSONに反映されていません: {service_id}"
        )
        return None

    # DBデータ軽量化
    for section in [
        "models",
        "features",
        "limitations",
        "notes",
    ]:
        for item in service_data.get(section, []):
            description = item.get("description")
            if isinstance(description, str):
                item["description"] = description[:200]

    for section in ["models", "plans", "features"]:
        for item in service_data.get(section, []):
            aliases = item.get("aliases")
            if isinstance(aliases, list):
                item["aliases"] = aliases[:3]

    now = datetime.now(
        ZoneInfo("Asia/Tokyo")
    ).date().isoformat()

    service_data["updated_at"] = now
    service_data["last_verified"] = now

    # 公式ページは全モデル・全機能の完全な一覧とは限らないため、
    # 今回見つからなかった項目を提供終了扱いにしない。
    service_data["_inventory_complete"] = False

    log_info(
        f"公式情報の整理完了: {service_id} / 取得元 {len(official_sources)}件"
    )

    return service_data


def fetch_latest_info(client, services):
    """
    指定したサービスの最新情報を取得し、
    AI知識DBへ反映する。
    """

    for service_id in services:

        if (
            not needs_update(service_id)
            and not needs_retry(service_id)
        ):
            log_info(
                f"{service_id} は更新不要のためスキップ"
            )
            continue

        log_info(
            f"{service_id} の最新情報を取得します"
        )

        try:
            service_data = fetch_service_info(
                client,
                service_id,
            )

        except (GeminiDailyQuotaExceeded, GeminiServiceUnavailable):
            # 日次クォータ超過・503連続発生は同じAPIへの後続呼び出しを
            # 止める必要があるため、main.py側へ伝える。
            raise

        except Exception as e:
            log_error(
                f"{service_id} の公式情報取得に失敗しました: {e}"
            )
            mark_update_failed(service_id)
            continue

        if service_data is None:
            mark_update_failed(
                service_id
            )
            continue

        service_data["update_failed"] = False


        # ==========================
        # AI知識DBへ反映
        # ==========================

        merge_service(
            service_id,
            service_data,
        )

        log_info(
            f"{service_id} のAI知識DBへの反映が完了しました"
        )