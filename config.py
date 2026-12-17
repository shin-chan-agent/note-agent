# Geminiモデル設定
GEMINI_MODEL_ARTICLE = "gemini-3.5-flash-lite"
GEMINI_MODEL_EVALUATION = "gemini-3.5-flash-lite"
GEMINI_MODEL_REWRITE = "gemini-3.5-flash-lite"
GEMINI_MODEL_SNS = "gemini-3.5-flash-lite"
GEMINI_MODEL_VIDEO = "gemini-3.5-flash-lite"
GEMINI_MODEL_LATEST = "gemini-3.5-flash-lite"


# 品質チェック設定
MIN_SCORE = 90
MIN_SEO_SCORE = 90
MAX_REWRITE = 3
MAX_ARTICLE_LENGTH = 9500


# APIリトライ設定
MAX_RETRY = 3
GOOGLE_SEARCH_RETRY_WAIT = 5
GEMINI_RETRY_WAIT = 60
EVALUATION_RETRY_WAIT = 5


# AI知識DB更新設定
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
        "official_sources": [
            {"name": "ChatGPT Release Notes", "url": "https://help.openai.com/en/articles/6825453-chatgpt-release-notes"},
            {"name": "OpenAI API Pricing", "url": "https://platform.openai.com/pricing/"},
            {"name": "OpenAI API Platform", "url": "https://openai.com/api/"},
        ],
    },

    "gemini": {
        "name": "Gemini",
        "enabled": True,
        "official_domains": [
            "ai.google.dev",
            "aistudio.google.com",
            "gemini.google",
            "cloud.google.com",
            "deepmind.google",
            "developers.googleblog.com",
        ],
        "official_sources": [
            {"name": "Gemini Apps Release Notes", "url": "https://gemini.google/release-notes/"},
            {"name": "Gemini API Models", "url": "https://ai.google.dev/gemini-api/docs/models"},
            {"name": "Gemini API Pricing", "url": "https://ai.google.dev/gemini-api/docs/pricing"},
        ],
    },

    "claude": {
        "name": "Claude",
        "enabled": True,
        "official_domains": [
            "anthropic.com",
            "docs.anthropic.com",
            "claude.com",
        ],
        "official_sources": [
            {"name": "Claude Changelog", "url": "https://claude.com/changelog"},
            {"name": "Claude Model Deprecations", "url": "https://docs.anthropic.com/en/docs/about-claude/model-deprecations"},
            {"name": "Claude API Pricing", "url": "https://docs.anthropic.com/en/docs/about-claude/pricing"},
        ],
    },

    "claude_code": {
        "name": "Claude Code",
        "enabled": True,
        "official_domains": [
            "anthropic.com",
            "claude.com",
            "docs.anthropic.com",
        ],
        "official_sources": [
            {"name": "Claude Changelog", "url": "https://claude.com/changelog"},
            {"name": "Claude Code Documentation", "url": "https://docs.anthropic.com/en/docs/claude-code/overview"},
        ],
    },

    "copilot": {
        "name": "Microsoft Copilot",
        "enabled": True,
        "official_domains": [
            "copilot.microsoft.com",
            "support.microsoft.com",
            "microsoft.com",
            "learn.microsoft.com",
        ],
        "official_sources": [
            {"name": "Microsoft Copilot App Updates", "url": "https://support.microsoft.com/en-us/microsoft-copilot-app/learning/changes-microsoft-copilot-app"},
            {"name": "Microsoft 365 Copilot Release Notes", "url": "https://learn.microsoft.com/en-us/microsoft-365/copilot/release-notes"},
        ],
    },

    "perplexity": {
        "name": "Perplexity",
        "enabled": True,
        "official_domains": [
            "perplexity.ai",
            "docs.perplexity.ai",
        ],
        "official_sources": [
            {"name": "Perplexity Changelog", "url": "https://www.perplexity.ai/changelog"},
            {"name": "Perplexity Plans and Pricing", "url": "https://www.perplexity.ai/ja/hub/pricing"},
        ],
    },

    "gemini_notebook": {
        "name": "Gemini Notebook",
        "enabled": True,
        "official_domains": [
            "notebooklm.google.com",
            "support.google.com",
            "blog.google",
            "workspaceupdates.googleblog.com",
        ],
        "official_sources": [
            {"name": "Google Workspace Updates - NotebookLM", "url": "https://workspaceupdates.googleblog.com/search/label/NotebookLM"},
            {"name": "Google NotebookLM Product Blog", "url": "https://blog.google/innovation-and-ai/products/notebooklm/"},
        ],
    },

    "canva": {
        "name": "Canva",
        "enabled": True,
        "official_domains": [
            "canva.com",
            "canva.dev",
        ],
        "official_sources": [
            {
                "name": "Canva Product Newsroom",
                "url": "https://www.canva.com/newsroom/news/?category=product",
                "fallback_urls": [
                    "https://www.canva.com/ja_jp/newsroom/news/",
                    "https://www.canva.com/newsroom/news/",
                ],
            },
            {
                "name": "Canva Pricing",
                "url": "https://www.canva.com/pricing/",
                "fallback_urls": [
                    "https://www.canva.com/pricing/?region=japan",
                ],
            },
        ],
    },

    "capcut": {
        "name": "CapCut",
        "enabled": True,
        "official_domains": [
            "capcut.com",
            "support.capcut.com",
        ],
        "official_sources": [
            {"name": "CapCut New Releases", "url": "https://www.capcut.com/resource/new-release"},
        ],
    },
}