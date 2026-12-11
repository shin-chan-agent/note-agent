from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from config import (
    AI_SERVICES,
    KNOWLEDGE_UPDATE_INTERVAL_DAYS,
    MAX_KNOWLEDGE_AGE_DAYS,
    MISSING_LIMIT,
)


KNOWLEDGE_FILE = Path(__file__).parent / "ai_knowledge.json"

LIST_FIELDS = [
    "models",
    "plans",
    "features",
    "limitations",
    "notes",
]

TOKYO_TZ = ZoneInfo("Asia/Tokyo")


def parse_datetime(date_text):
    """
    DBの日付文字列をdatetimeへ変換する。

    タイムゾーンなし、または日付のみの場合は東京時間として扱う。
    不正な日付の場合はNoneを返す。
    """

    if not date_text:
        return None

    try:
        dt = datetime.fromisoformat(
            str(date_text)
        )
    except (TypeError, ValueError):
        return None

    if dt.tzinfo is None:
        dt = dt.replace(
            tzinfo=TOKYO_TZ
        )

    return dt


def create_default_knowledge():
    """初期状態のAI知識DBを作成する。"""

    return {
        "version": 1,
        "services": {
            service_id: {
                "name": service["name"],
                "last_verified": None,
                "updated_at": None,
                "update_failed": False,
                "sources": [],
                "models": [],
                "plans": [],
                "features": [],
                "limitations": [],
                "notes": [],
            }
            for service_id, service in AI_SERVICES.items()
        },
    }


def load_knowledge():
    """
    AI知識DBを読み込む。

    ファイルが存在しない場合だけ初期DBを作成する。
    既存ファイルのJSON破損時に初期DBで上書きしない。
    """

    if not KNOWLEDGE_FILE.exists():
        data = create_default_knowledge()
        save_knowledge(data)
        return data

    with open(
        KNOWLEDGE_FILE,
        "r",
        encoding="utf-8",
    ) as f:
        data = json.load(f)

    if not isinstance(data, dict):
        raise ValueError(
            "AI知識DBの最上位構造がdictではありません。"
        )

    services = data.get("services")

    if not isinstance(services, dict):
        raise ValueError(
            "AI知識DBのservicesがdictではありません。"
        )

    # 新しく追加されたAIサービスがあれば、空の初期枠を追加する。
    for service_id, service in AI_SERVICES.items():
        if service_id not in services:
            services[service_id] = {
                "name": service["name"],
                "last_verified": None,
                "updated_at": None,
                "update_failed": False,
                "sources": [],
                "models": [],
                "plans": [],
                "features": [],
                "limitations": [],
                "notes": [],
            }

    return data


def save_knowledge(data):
    """
    AI知識DBを一時ファイルへ書き込み、成功後に置き換える。

    書き込み途中で例外が発生しても、元のDBファイルを残す。
    """

    KNOWLEDGE_FILE.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=KNOWLEDGE_FILE.parent,
            prefix=f"{KNOWLEDGE_FILE.name}.",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)

            json.dump(
                data,
                temp_file,
                ensure_ascii=False,
                indent=4,
            )

            temp_file.flush()
            os.fsync(temp_file.fileno())

        os.replace(
            temp_path,
            KNOWLEDGE_FILE,
        )

    finally:
        if temp_path and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass

    print("[INFO] AI知識DB保存")
    print(
        f"[DEBUG] 保存パス: {KNOWLEDGE_FILE}"
    )
    print(
        f"[DEBUG] 更新日時: {KNOWLEDGE_FILE.stat().st_mtime}"
    )


def _service_needs_update(service):
    """読み込み済みサービス情報から更新要否を判定する。"""

    if not isinstance(service, dict):
        return True

    if service.get("update_failed", False):
        return True

    updated_time = parse_datetime(
        service.get("updated_at")
    )

    if updated_time is None:
        return True

    elapsed_days = (
        datetime.now(timezone.utc) - updated_time
    ).total_seconds() / 86400

    return elapsed_days >= KNOWLEDGE_UPDATE_INTERVAL_DAYS


def needs_update(service_id):
    """指定サービスのAI知識DB更新が必要か判定する。"""

    data = load_knowledge()
    service = data["services"].get(service_id)

    return _service_needs_update(service)


def needs_retry(service_id):
    """前回の更新が失敗したサービスか判定する。"""

    data = load_knowledge()
    service = data["services"].get(service_id)

    if not isinstance(service, dict):
        return True

    return bool(
        service.get("update_failed", False)
    )


def is_knowledge_too_old(service_id):
    """
    最後の正常確認からMAX_KNOWLEDGE_AGE_DAYS以上経過したか判定する。

    日付が存在しない、または不正な場合は安全のためTrueとする。
    """

    data = load_knowledge()
    service = data["services"].get(service_id)

    if not isinstance(service, dict):
        return True

    verified_time = parse_datetime(
        service.get("last_verified")
    )

    if verified_time is None:
        return True

    elapsed_days = (
        datetime.now(timezone.utc) - verified_time
    ).total_seconds() / 86400

    return elapsed_days >= MAX_KNOWLEDGE_AGE_DAYS


def get_background_update_service(exclude_services):
    """
    除外対象以外から更新日時が最も古いサービスを1件返す。

    一度も取得していないサービスを最優先する。
    更新失敗したサービスも再取得対象とする。
    """

    data = load_knowledge()
    excluded = set(exclude_services or [])
    candidates = []

    for service_id, service in data["services"].items():
        if service_id in excluded:
            continue

        if not _service_needs_update(service):
            continue

        updated_time = None

        if isinstance(service, dict):
            updated_time = parse_datetime(
                service.get("updated_at")
            )

        candidates.append(
            (updated_time, service_id)
        )

    if not candidates:
        return None

    candidates.sort(
        key=lambda item: (
            item[0] is not None,
            item[0] or datetime.min.replace(
                tzinfo=timezone.utc
            ),
        )
    )

    return candidates[0][1]


def get_oldest_update_services(
    service_ids,
    limit=2,
):
    """
    更新が必要なサービスを更新日時の古い順に取得する。

    更新日時がない、または不正なサービスを最優先する。
    最大取得件数はlimitで指定する。
    """

    data = load_knowledge()
    candidates = []

    for service_id in service_ids:
        service = data["services"].get(service_id)

        if not _service_needs_update(service):
            continue

        updated_time = None

        if isinstance(service, dict):
            updated_time = parse_datetime(
                service.get("updated_at")
            )

        candidates.append(
            (updated_time, service_id)
        )

    candidates.sort(
        key=lambda item: (
            item[0] is not None,
            item[0] or datetime.min.replace(
                tzinfo=timezone.utc
            ),
        )
    )

    try:
        limit = max(0, int(limit))
    except (TypeError, ValueError):
        limit = 0

    return [
        service_id
        for _, service_id in candidates[:limit]
    ]


def mark_update_failed(service_id):
    """最新情報取得失敗を記録する。"""

    data = load_knowledge()
    service = data["services"].get(service_id)

    if not isinstance(service, dict):
        return

    service["update_failed"] = True
    save_knowledge(data)


def get_service(service_id):
    """指定サービスの情報を取得する。"""

    data = load_knowledge()
    return data["services"].get(service_id)


def filter_active_items(items):
    """
    現在利用可能な情報だけを抽出する。

    不正な型の要素も除外し、item.get()による例外を防ぐ。
    deprecated / discontinuedは除外する。
    """

    if not isinstance(items, list):
        return []

    return [
        item
        for item in items
        if isinstance(item, dict)
        and item.get("status", "available")
        not in ("deprecated", "discontinued")
    ]


def _short_text(value, length=80):
    if not isinstance(value, str):
        return ""

    return value[:length]


def get_article_knowledge(service_ids):
    """記事生成用に必要な情報だけを返す。"""

    data = load_knowledge()
    result = {}

    for service_id in service_ids:
        service = data["services"].get(service_id)

        if not isinstance(service, dict):
            continue

        models = filter_active_items(
            service.get("models", [])
        )
        plans = filter_active_items(
            service.get("plans", [])
        )
        features = filter_active_items(
            service.get("features", [])
        )
        limitations = filter_active_items(
            service.get("limitations", [])
        )
        notes = filter_active_items(
            service.get("notes", [])
        )

        result[service_id] = {
            "name": service.get("name"),
            "updated_at": service.get("updated_at"),
            "models": [
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "status": item.get("status"),
                    "description": _short_text(
                        item.get("description")
                    ),
                }
                for item in models
            ],
            "plans": [
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "status": item.get("status"),
                    "description": _short_text(
                        item.get("description")
                    ),
                    "pricing": (
                        item.get("pricing")
                        if isinstance(item.get("pricing"), list)
                        else []
                    ),
                }
                for item in plans
            ],
            "features": [
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "status": item.get("status"),
                    "description": _short_text(
                        item.get("description")
                    ),
                }
                for item in features
            ],
            "limitations": [
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "status": item.get("status"),
                    "description": _short_text(
                        item.get("description")
                    ),
                }
                for item in limitations
            ],
            "notes": [
                {
                    "id": item.get("id"),
                    "title": item.get("title"),
                    "status": item.get("status"),
                    "description": _short_text(
                        item.get("description")
                    ),
                }
                for item in notes
            ],
        }

    return result


def get_services(service_ids):
    """指定したサービス情報からdeprecated / discontinuedを除外して返す。"""

    data = load_knowledge()
    services = {}

    for service_id in service_ids:
        service = data["services"].get(service_id)

        if not isinstance(service, dict):
            continue

        service_copy = deepcopy(service)

        for field in LIST_FIELDS:
            service_copy[field] = filter_active_items(
                service_copy.get(field, [])
            )

        services[service_id] = service_copy

    return services


def update_service(
    service_id,
    service_data,
):
    """指定サービスの情報を完全更新する。"""

    if not isinstance(service_data, dict):
        raise ValueError("service_dataはdictである必要があります。")

    data = load_knowledge()
    data["services"][service_id] = deepcopy(service_data)
    save_knowledge(data)


def merge_service(
    service_id,
    service_data,
):
    """
    指定サービスの情報を差分更新する。

    ・新規項目 → 追加
    ・既存項目 → 更新
    ・今回取得できなかった項目 → 原則維持
    ・空リスト → 取得結果が不十分な可能性があるため、
      既存項目のmissing_countを増やさず維持
    """

    if not isinstance(service_data, dict):
        raise ValueError("service_dataはdictである必要があります。")

    data = load_knowledge()

    # ========================================
    # 新規サービス
    # ========================================

    if service_id not in data["services"]:
        new_service = deepcopy(service_data)
        new_service.setdefault("update_failed", False)

        for section in LIST_FIELDS:
            section_items = new_service.get(section, [])

            if not isinstance(section_items, list):
                raise ValueError(
                    f"{section}はlistである必要があります。"
                )

            for item in section_items:
                if isinstance(item, dict):
                    item.setdefault("missing_count", 0)

        data["services"][service_id] = new_service
        save_knowledge(data)

        print("[INFO] 新規サービス保存")
        return data["services"][service_id]

    # ========================================
    # 既存サービス
    # ========================================

    current = data["services"][service_id]

    if not isinstance(current, dict):
        raise ValueError(
            f"既存サービスDBの構造が不正です: {service_id}"
        )

    for key, value in service_data.items():
        if key in LIST_FIELDS:
            if not isinstance(value, list):
                raise ValueError(
                    f"{key}はlistである必要があります。"
                )

            current[key] = merge_list_items(
                current.get(key, []),
                value,
            )

        elif isinstance(value, dict):
            if key not in current or not isinstance(current[key], dict):
                current[key] = deepcopy(value)
            else:
                current[key].update(deepcopy(value))

        else:
            current[key] = deepcopy(value)

    # ========================================
    # 今回取得できなかった項目を確認
    # ========================================

    for section in LIST_FIELDS:
        if section not in service_data:
            continue

        mark_missing_items(
            current.get(section, []),
            service_data[section],
        )

    # ========================================
    # 更新成功
    # ========================================

    current["update_failed"] = False
    save_knowledge(data)

    return current


def mark_missing_items(
    old_items,
    new_items,
):
    """
    今回取得できなかった項目を管理する。

    1回取得できない：missing_count +1
    MISSING_LIMIT回連続で取得できない：discontinued
    再取得できた：missing_count = 0

    空リストの場合は、検索結果が不完全だった可能性を考慮し、
    全項目のmissing_countを増やさない。
    """

    if not isinstance(old_items, list):
        return

    if not isinstance(new_items, list) or not new_items:
        return

    new_map = {
        item["id"]: item
        for item in new_items
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and item["id"].strip()
    }

    for old_item in old_items:
        if not isinstance(old_item, dict):
            continue

        item_id = old_item.get("id")

        if not isinstance(item_id, str) or not item_id.strip():
            continue

        if item_id in new_map:
            old_item["missing_count"] = 0

            new_item = new_map[item_id]

            if "status" in new_item:
                old_item["status"] = new_item["status"]

        else:
            previous_count = old_item.get("missing_count", 0)

            if not isinstance(previous_count, int) or previous_count < 0:
                previous_count = 0

            old_item["missing_count"] = previous_count + 1

            if old_item["missing_count"] >= MISSING_LIMIT:
                old_item["status"] = "discontinued"


def merge_list_items(
    current_list,
    new_list,
):
    """IDをキーにリスト型データを差分更新する。"""

    if not isinstance(current_list, list):
        current_list = []

    if not isinstance(new_list, list):
        raise ValueError("new_listはlistである必要があります。")

    # 空リストは欠落情報として扱い、既存データを維持する。
    if not new_list:
        return current_list

    current_map = {
        item["id"]: item
        for item in current_list
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and item["id"].strip()
    }

    for new_item in new_list:
        if not isinstance(new_item, dict):
            raise ValueError("リスト要素はdictである必要があります。")

        item_id = new_item.get("id")

        if not isinstance(item_id, str) or not item_id.strip():
            raise ValueError("リスト要素に有効なidがありません。")

        if item_id in current_map:
            current_map[item_id].update(
                deepcopy(new_item)
            )
            current_map[item_id]["missing_count"] = 0

        else:
            new_item_copy = deepcopy(new_item)
            new_item_copy.setdefault("missing_count", 0)
            current_list.append(new_item_copy)
            current_map[item_id] = new_item_copy

    return current_list


def merge_list_by_id(
    old_list,
    new_list,
):
    """IDをキーにリストをマージし、古いデータは削除しない。"""

    old_list = old_list if isinstance(old_list, list) else []
    new_list = new_list if isinstance(new_list, list) else []

    merged = {}

    for item in old_list:
        if (
            isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and item["id"].strip()
        ):
            merged[item["id"]] = deepcopy(item)

    for item in new_list:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("id"), str)
            or not item["id"].strip()
        ):
            continue

        merged[item["id"]] = deepcopy(item)

    return list(merged.values())