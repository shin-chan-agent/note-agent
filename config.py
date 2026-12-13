# ========================================
# Geminiモデル設定
# ========================================

GEMINI_MODEL_ARTICLE = "gemini-2.5-flash"
GEMINI_MODEL_EVALUATION = "gemini-2.5-flash"
GEMINI_MODEL_REWRITE = "gemini-2.5-flash"
GEMINI_MODEL_SNS = "gemini-2.5-flash"
GEMINI_MODEL_VIDEO = "gemini-2.5-flash"
GEMINI_MODEL_LATEST = "gemini-2.5-flash"


# ========================================
# 品質チェック設定
# ========================================

MIN_SCORE = 90
MIN_SEO_SCORE = 90
MAX_REWRITE = 3
MAX_ARTICLE_LENGTH = 9500


# ========================================
# APIリトライ設定
# ========================================

MAX_RETRY = 3
GOOGLE_SEARCH_RETRY_WAIT = 5
GEMINI_RETRY_WAIT = 60
EVALUATION_RETRY_WAIT = 5


# ========================================
# Geminiクォータ判定
# ========================================

# 日次クォータを示す可能性が高い識別子。
# 単なるHTTP 429 / RESOURCE_EXHAUSTEDだけでは
# 日次クォータと判定しない。
GEMINI_DAILY_QUOTA_MARKERS = (
    "generaterequestsperdayperproject",
    "generatecontentrequestsperdayperproject",
    "generate_content_free_tier_requests",
    "groundedresponsesperday",
    "requests_per_day",
    "requests per day",
    "per_day",
    "per-day",
    "perday",
    "daily quota",
    "daily limit",
    "daily request",
)


# ========================================
# AI知識DB更新設定
# ========================================

KNOWLEDGE_UPDATE_INTERVAL_DAYS = 7
MAX_KNOWLEDGE_AGE_DAYS = 28
MISSING_LIMIT = 2


# ========================================
# AIサービス
# ========================================

AI_SERVICES = {
    "chatgpt": {
        "name": "ChatGPT",
        "enabled": True,
        "official_domains": [
            "openai.com",
            "platform.openai.com",
            "help.openai.com",
        ],
    },
    "gemini": {
        "name": "Gemini",
        "enabled": True,
        "official_domains": [
            "ai.google.dev",
            "cloud.google.com",
            "deepmind.google",
            "developers.googleblog.com",
        ],
    },
    "claude": {
        "name": "Claude",
        "enabled": True,
        "official_domains": [
            "anthropic.com",
            "docs.anthropic.com",
        ],
    },
    "claude_code": {
        "name": "Claude Code",
        "enabled": True,
        "official_domains": [
            "anthropic.com",
        ],
    },
    "copilot": {
        "name": "Microsoft Copilot",
        "enabled": True,
        "official_domains": [
            "copilot.microsoft.com",
            "support.microsoft.com",
            "microsoft.com",
        ],
    },
    "perplexity": {
        "name": "Perplexity",
        "enabled": True,
        "official_domains": [
            "perplexity.ai",
        ],
    },
    "gemini_notebook": {
        "name": "Gemini Notebook",
        "enabled": True,
        "official_domains": [
            "notebooklm.google.com",
            "support.google.com",
            "blog.google",
        ],
    },
    "canva": {
        "name": "Canva",
        "enabled": True,
        "official_domains": [
            "canva.com",
            "canva.dev",
        ],
    },
    "capcut": {
        "name": "CapCut",
        "enabled": True,
        "official_domains": [
            "capcut.com",
            "support.capcut.com",
        ],
    },
}