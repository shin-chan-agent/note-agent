from datetime import datetime
from zoneinfo import ZoneInfo

from google.genai import types

from config import (
    AI_SERVICES,
    GEMINI_MODEL_LATEST,
)

from utils.logger import (
    log_info,
    log_error,
    log_warning,
)

from utils.gemini_client import call_gemini
from utils.json_parser import parse_json

from utils.knowledge_manager import (
    merge_service,
    needs_update,
    mark_update_failed,
)


ALLOWED_STATUSES = {
    "available",
    "deprecated",
    "discontinued",
}

LIST_FIELDS = (
    "models",
    "plans",
    "features",
    "limitations",
    "notes",
)

ITEM_NAME_FIELDS = {
    "models": "name",
    "plans": "name",
    "features": "name",
    "limitations": "name",
    "notes": "title",
}


def create_prompt(service):
    """最新情報取得用プロンプトを作成する。"""

    official_domains = "\n".join(
        f"- {domain}"
        for domain in service["official_domains"]
    )

    return f"""
あなたはAIサービスの公式情報を整理する専門家です。

Google Searchを利用し、
「{service["name"]}」の最新情報を取得してください。

【情報取得ルール】

以下の公式ドメインを最優先してください。

{official_domains}

これらのドメインに情報が存在しない場合のみ、
信頼できる第三者サイトを利用してください。

【重要】

・公式サイトを最優先してください。
・公式ドキュメントを優先してください。
・推測は禁止です。
・情報が存在しない項目は、"null" または "[]" を設定してください。

【取得対象】

・利用可能なモデル
　　→ すべて列挙してください。
　　　 無料・有料を問いません。
　　　 API専用モデルも含めてください。
・料金プラン
・API料金
・機能
　　→ 主要機能を漏れ無く列挙してください。
・制限事項
・注意事項

【情報の条件】

・現在提供中の情報を取得してください。
・公開予定・提供予定・開発予定の情報は含めないでください。
・非推奨だが利用可能なものは "deprecated" を設定してください。
・提供終了・新規利用不可のものは "discontinued" を設定してください。
・現在利用可能なものは "available" を設定してください。

【statusルール】

各リスト項目には必ず "status" を含めてください。
使用できる値は次の3つのみです。

・available：現在利用可能
・deprecated：非推奨だが利用可能
・discontinued：提供終了・新規利用不可

statusが判断できない場合は推測せず、availableを使用してください。

【IDルール】

models / plans / features / limitations / notesの各項目には、
必ず一意で安定した英数字のidを付けてください。
同じ項目は次回取得時も同じidを使用してください。

【出力】

・JSONのみ返してください。
・Markdown禁止
・コードブロック禁止
・説明禁止
・コメント禁止

以下のJSON構造を厳密に守ってください。

{{
  "name": "",
  "status": "available",
  "last_verified": "",
  "updated_at": "",
  "sources": [
    {{
      "name": "",
      "url": "",
      "verified_at": ""
    }}
  ],
  "models": [
    {{
      "id": "",
      "name": "",
      "aliases": [],
      "status": "available",
      "effective_date": "",
      "last_updated": "",
      "description": "",
      "modalities": [],
      "api_available": true
    }}
  ],
  "plans": [
    {{
      "id": "",
      "name": "",
      "aliases": [],
      "status": "available",
      "effective_date": "",
      "last_updated": "",
      "billing": "",
      "description": "",
      "pricing": [
        {{
          "name": "",
          "unit": "",
          "price": "",
          "currency": ""
        }}
      ]
    }}
  ],
  "features": [
    {{
      "id": "",
      "name": "",
      "aliases": [],
      "status": "available",
      "effective_date": "",
      "last_updated": "",
      "description": "",
      "category": ""
    }}
  ],
  "limitations": [
    {{
      "id": "",
      "name": "",
      "status": "available",
      "last_updated": "",
      "description": "",
      "category": ""
    }}
  ],
  "notes": [
    {{
      "id": "",
      "title": "",
      "category": "",
      "status": "available",
      "description": "",
      "last_updated": ""
    }}
  ]
}}
"""


def _is_nonempty_string(value):
    return isinstance(value, str) and bool(value.strip())


def validate_service_data(service_data, service_id):
    """
    Geminiから返されたJSONの構造と各項目を検証する。

    不完全・不正なデータの場合はFalseを返し、DBへの保存を防ぐ。
    """

    if not isinstance(service_data, dict):
        log_error(
            f"最新情報JSONがdictではありません: {service_id}"
        )
        return False

    if not _is_nonempty_string(service_data.get("name")):
        log_error(
            f"最新情報JSONのnameが不正です: {service_id}"
        )
        return False

    for field in LIST_FIELDS:
        if field not in service_data:
            log_error(
                f"最新情報JSONに必須項目がありません: "
                f"{service_id} / {field}"
            )
            return False

        if not isinstance(service_data[field], list):
            log_error(
                f"最新情報JSONの{field}がlistではありません: "
                f"{service_id}"
            )
            return False

        seen_ids = set()
        name_field = ITEM_NAME_FIELDS[field]

        for index, item in enumerate(service_data[field]):
            if not isinstance(item, dict):
                log_error(
                    f"{service_id}.{field}[{index}]がdictではありません。"
                )
                return False

            item_id = item.get("id")

            if not _is_nonempty_string(item_id):
                log_error(
                    f"{service_id}.{field}[{index}]のidが不正です。"
                )
                return False

            if item_id in seen_ids:
                log_error(
                    f"{service_id}.{field}に重複idがあります: {item_id}"
                )
                return False

            seen_ids.add(item_id)

            if not _is_nonempty_string(item.get(name_field)):
                log_error(
                    f"{service_id}.{field}[{index}]の"
                    f"{name_field}が不正です。"
                )
                return False

            status = item.get("status")

            if status not in ALLOWED_STATUSES:
                log_error(
                    f"{service_id}.{field}[{index}]のstatusが不正です: "
                    f"{status}"
                )
                return False

            for list_field in ("aliases", "modalities"):
                if list_field in item:
                    values = item[list_field]

                    if (
                        not isinstance(values, list)
                        or not all(
                            isinstance(value, str)
                            for value in values
                        )
                    ):
                        log_error(
                            f"{service_id}.{field}[{index}]."
                            f"{list_field}が不正です。"
                        )
                        return False

            if "pricing" in item:
                pricing = item["pricing"]

                if not isinstance(pricing, list):
                    log_error(
                        f"{service_id}.plans[{index}].pricingがlistではありません。"
                    )
                    return False

                if not all(
                    isinstance(price_item, dict)
                    for price_item in pricing
                ):
                    log_error(
                        f"{service_id}.plans[{index}].pricingの要素が不正です。"
                    )
                    return False

            if (
                "api_available" in item
                and not isinstance(item["api_available"], bool)
            ):
                log_error(
                    f"{service_id}.{field}[{index}].api_availableがboolではありません。"
                )
                return False

    sources = service_data.get("sources", [])

    if not isinstance(sources, list):
        log_error(
            f"最新情報JSONのsourcesがlistではありません: {service_id}"
        )
        return False

    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            log_error(
                f"{service_id}.sources[{index}]がdictではありません。"
            )
            return False

        if not _is_nonempty_string(source.get("url")):
            log_error(
                f"{service_id}.sources[{index}]のurlが不正です。"
            )
            return False

    return True


def fetch_service_info(client, service_id):
    """1サービス分の最新情報を取得する。"""

    service = AI_SERVICES.get(service_id)

    if not isinstance(service, dict):
        raise ValueError(
            f"AI_SERVICESにサービスが登録されていません: {service_id}"
        )

    if not service.get("enabled", True):
        raise ValueError(
            f"無効化されているサービスです: {service_id}"
        )

    prompt = create_prompt(service)

    response = call_gemini(
        client,
        model=GEMINI_MODEL_LATEST,
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[
                types.Tool(
                    google_search=types.GoogleSearch()
                )
            ]
        ),
    )

    response_text = getattr(response, "text", None)

    if not isinstance(response_text, str) or not response_text.strip():
        raise ValueError(
            f"Gemini response is empty: {service_id}"
        )

    # 取得レスポンスの保存はデバッグ用途。保存失敗でDB処理を止めない。
    try:
        with open(
            "gemini_response.txt",
            "w",
            encoding="utf-8",
        ) as f:
            f.write(response_text)
    except OSError as e:
        log_warning(
            f"Geminiレスポンスのデバッグ保存に失敗しました: {e}"
        )

    try:
        service_data = parse_json(response_text)
    except Exception as e:
        log_error(
            f"JSON解析失敗: {service_id} / {e}"
        )
        return None

    if not validate_service_data(service_data, service_id):
        return None

    # ========================================
    # DBデータ軽量化
    # ========================================

    service_data["sources"] = service_data.get("sources", [])[:5]

    # descriptionを200文字までに制限
    for section in LIST_FIELDS:
        for item in service_data[section]:
            description = item.get("description")

            if isinstance(description, str):
                item["description"] = description[:200]

    # aliasesを最大3件に制限
    for section in ("models", "plans", "features"):
        for item in service_data[section]:
            aliases = item.get("aliases")

            if isinstance(aliases, list):
                item["aliases"] = aliases[:3]

    # modalitiesの件数も過剰にならないよう制限
    for item in service_data["models"]:
        modalities = item.get("modalities")

        if isinstance(modalities, list):
            item["modalities"] = modalities[:10]

    # ========================================
    # DB更新日時
    # ========================================

    now = datetime.now(
        ZoneInfo("Asia/Tokyo")
    ).isoformat(timespec="seconds")

    service_data["updated_at"] = now
    service_data["last_verified"] = now
    service_data["update_failed"] = False

    log_info(
        f"取得サービス: {service_id}"
    )

    return service_data


def fetch_latest_info(client, services):
    """
    指定サービスの最新情報を取得し、AI知識DBへ反映する。

    戻り値:
        {
            "succeeded": [...],
            "failed": [...],
            "skipped": [...]
        }

    API例外は失敗フラグを記録したうえで呼び出し元へ再送出する。
    日次クォータ超過時は呼び出し元で残りの更新を停止できる。
    """

    result = {
        "succeeded": [],
        "failed": [],
        "skipped": [],
    }

    for service_id in services:
        try:
            if not needs_update(service_id):
                log_info(
                    f"{service_id} は更新不要のためスキップ"
                )
                result["skipped"].append(service_id)
                continue

            log_info(
                f"{service_id} の最新情報を取得します"
            )

            service_data = fetch_service_info(
                client,
                service_id,
            )

            if service_data is None:
                mark_update_failed(service_id)
                result["failed"].append(service_id)
                log_error(
                    f"{service_id} はJSON解析または検証に失敗したため、"
                    "DBを更新しませんでした。"
                )
                continue

            # ==============================
            # AI知識DBへ反映
            # ==============================

            merge_service(
                service_id,
                service_data,
            )

            result["succeeded"].append(service_id)

            log_info(
                f"{service_id} のAI知識DBへの反映が完了しました"
            )

        except Exception as e:
            # 途中のAPI例外・DB反映例外を失敗として記録し、
            # 日次クォータ例外も含めて呼び出し元へ伝える。
            try:
                mark_update_failed(service_id)
            except Exception as mark_error:
                log_error(
                    f"{service_id} の更新失敗フラグ保存にも失敗しました: "
                    f"{mark_error}"
                )

            log_error(
                f"{service_id} の最新情報更新に失敗しました: {e}"
            )
            raise

    return result