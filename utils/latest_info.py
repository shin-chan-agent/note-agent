from datetime import datetime
from zoneinfo import ZoneInfo

from utils.logger import (
    log_info,
    log_error,
)

from google.genai import types

from config import (
    AI_SERVICES,
    GEMINI_MODEL_LATEST,
)

from utils.gemini_client import call_gemini

from utils.json_parser import parse_json

from utils.knowledge_manager import (
    merge_service,
    needs_update,
    needs_retry,
    mark_update_failed,
)


def create_prompt(service):
    """
    最新情報取得用プロンプトを作成する。
    """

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
・情報が存在しない項目は、
　　"null" または "[]"
　を設定してください。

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

各項目には必ず "status" を含めてください。
使用できる値は次の3つのみです。

　・available
　　　現在利用可能
　・deprecated
　　　非推奨だが利用可能
　・discontinued
　　　提供終了・新規利用不可

statusが判断できない場合は推測せず、availableを使用してください。

【出力】

・JSONのみ返してください。
・Markdown禁止
・コードブロック禁止
・説明禁止
・コメント禁止

以下のJSON構造を厳密に守ってください。

{{
  "name": "",
  "status": "",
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
      "status": "",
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
      "status": "",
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
      "status": "",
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
      "status": "",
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
      "status": "",
      "description": "",
      "last_updated": ""
    }}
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

    for index, source in enumerate(sources):

        if not isinstance(source, dict):
            log_error(
                f"最新情報JSONのsources[{index}]が"
                f"オブジェクトではありません: {service_id}"
            )
            return False

    return True


def fetch_service_info(client, service_id):
    """
    1サービス分の最新情報を取得する。
    """

    service = AI_SERVICES[service_id]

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

    # ==========================
    # JSON構造チェック
    # ==========================

    if not validate_service_data(
        service_data,
        service_id,
    ):
        return None

    # ==========================
    # AI知識DBデータ軽量化
    # ==========================

    # ① sourcesを最大5件
    if "sources" in service_data:
        service_data["sources"] = (
            service_data["sources"][:5]
        )

    # ② descriptionを200文字まで
    for section in [
        "models",
        "features",
        "limitations",
        "notes",
    ]:
        for item in service_data.get(
            section,
            [],
        ):
            if "description" in item:
                description = item.get(
                    "description"
                )

                if isinstance(
                    description,
                    str,
                ):
                    item["description"] = (
                        description[:200]
                    )

    # ③ aliasesを最大3件
    for section in [
        "models",
        "plans",
        "features",
    ]:
        for item in service_data.get(
            section,
            [],
        ):
            if "aliases" in item:

                aliases = item.get(
                    "aliases"
                )

                if isinstance(
                    aliases,
                    list,
                ):
                    item["aliases"] = aliases[:3]

    # ==========================
    # DB更新日時
    # ==========================

    now = datetime.now(
        ZoneInfo("Asia/Tokyo")
    ).date().isoformat()

    service_data["updated_at"] = now
    service_data["last_verified"] = now

    log_info(
        f"取得サービス: {service_id}"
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

        service_data = fetch_service_info(
            client,
            service_id,
        )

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