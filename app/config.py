"""全局配置：从 .env 读取，全部可用环境变量覆盖。"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=False)

# 桌面版（Electron 打包）通过环境变量把路径指到 resources 目录，
# 这时不能用源码树的相对路径，否则读写都会落到安装目录里（通常没有写权限）。
_DATA_HOME = os.getenv("PM_DATA_HOME", "").strip()
_DATA_ROOT = Path(_DATA_HOME) if _DATA_HOME else ROOT
# 桌面版传进来的就是 data 根目录本身，不要再拼一层 data/
_IS_DESKTOP = bool(os.getenv("PM_DESKTOP", "").strip())


def _s(key: str, default: str = "") -> str:
    v = os.getenv(key)
    return v.strip() if v and v.strip() else default


def _s_allow_empty(key: str, default: str = "") -> str:
    """区分「没设置」和「显式设为空」。

    _s() 会把空字符串当成未设置而回落到默认值，
    但 PM_EMBED_MODEL= 这种写法是用户主动要关闭功能，
    必须尊重，不能偷偷用默认值覆盖。
    """
    v = os.getenv(key)
    if v is None:
        return default
    return v.strip()


def _f(key: str, default: float) -> float:
    try:
        return float(_s(key, str(default)))
    except ValueError:
        return default


def _i(key: str, default: int) -> int:
    try:
        return int(_s(key, str(default)))
    except ValueError:
        return default


class Settings:
    # ---- LLM ----
    # 默认值只是占位，真实配置必须来自 .env / 环境变量。
    # 这里刻意不放作者本机的网关地址，避免别人 clone 后误以为能直接跑。
    LLM_BASE_URL: str = _s("PM_LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
    LLM_API_KEY: str = _s("PM_LLM_API_KEY", "") or _s("OPENAI_API_KEY", "")
    LLM_MODEL: str = _s("PM_LLM_MODEL", "deepseek-chat")
    LLM_FALLBACK_MODEL: str = _s("PM_LLM_FALLBACK_MODEL", "")
    LLM_TEMPERATURE: float = _f("PM_LLM_TEMPERATURE", 0.4)
    LLM_TIMEOUT: float = _f("PM_LLM_TIMEOUT", 180.0)
    LLM_MAX_TOKENS: int = _i("PM_LLM_MAX_TOKENS", 6000)

    # ---- Server ----
    HOST: str = _s("PM_HOST", "127.0.0.1")
    PORT: int = _i("PM_PORT", 8765)
    # 配置里的相对路径一律相对于数据根目录解析。
    # 桌面版 PM_DATA_HOME 已经是 data 根目录，不再额外拼 data/。
    DB_PATH: Path = (
        _DATA_ROOT / _s("PM_DB", "pmagent.db")
        if _IS_DESKTOP
        else _DATA_ROOT / _s("PM_DB", "data/pmagent.db")
    )
    WORKSPACE: Path = (
        _DATA_ROOT / _s("PM_WORKSPACE", "projects")
        if _IS_DESKTOP
        else _DATA_ROOT / _s("PM_WORKSPACE", "data/projects")
    )
    # 前端产物：优先用打包时指定的，其次是源码树里的 web/
    WEB_DIR: Path = (
        Path(_s("PM_WEB_DIR")) if _s("PM_WEB_DIR")
        else ROOT / "web"
    )

    # ---- PostgreSQL ----
    PG_HOST: str = _s("PM_PG_HOST", "127.0.0.1")
    PG_PORT: int = _i("PM_PG_PORT", 5433)
    PG_DB: str = _s("PM_PG_DB", "pmagent")
    PG_USER: str = _s("PM_PG_USER", "postgres")
    PG_PASSWORD: str = _s("PM_PG_PASSWORD", "postgres")
    PG_POOL_MIN: int = _i("PM_PG_POOL_MIN", 1)
    PG_POOL_MAX: int = _i("PM_PG_POOL_MAX", 8)

    @property
    def PG_DSN(self) -> str:
        from urllib.parse import quote_plus

        return (
            f"postgresql://{quote_plus(self.PG_USER)}:{quote_plus(self.PG_PASSWORD)}"
            f"@{self.PG_HOST}:{self.PG_PORT}/{self.PG_DB}"
        )

    # ---- 检索缓存 ----
    SEARCH_CACHE_TTL: int = _i("PM_SEARCH_CACHE_TTL", 3600)

    # ---- 向量化（pgvector 的向量来源）----
    # 网关没有 /v1/embeddings，所以向量在本地算。
    # 默认模型必须与 store_pg.VECTOR_DIM 一致（bge-m3 = 1024 维）。
    #
    # 留空（PM_EMBED_MODEL=）表示关闭语义检索，程序自动退回关键词模式，
    # 核心流程不受影响 —— 这也是不想装 torch 的用户省 6.5GB 的方式。
    # 注意用 _s_allow_empty：显式留空必须生效，不能被默认值覆盖。
    # 默认用相对路径 ./models/bge-m3，避免写死某个人的绝对路径。
    EMBED_MODEL: str = _s_allow_empty("PM_EMBED_MODEL", str(ROOT / "models" / "bge-m3"))
    EMBED_DEVICE: str = _s("PM_EMBED_DEVICE", "cpu")
    EMBED_HF_ENDPOINT: str = _s("PM_EMBED_HF_ENDPOINT", "https://hf-mirror.com")
    # 余弦相似度阈值：低于它不认为是同一意思
    EMBED_MIN_SCORE: float = _f("PM_EMBED_MIN_SCORE", 0.50)

    @property
    def EMBED_ENABLED(self) -> bool:
        """是否启用语义检索。模型路径留空即关闭。"""
        return bool(self.EMBED_MODEL.strip())

    # ---- Search ----
    # 中文查询用 360 相关度明显优于 bing，桌面版无 .env 时靠这个默认值
    SEARCH_ENGINE: str = _s("PM_SEARCH_ENGINE", "360")
    SEARCH_TOP_K: int = _i("PM_SEARCH_TOP_K", 5)
    SEARCH_TIMEOUT: float = _f("PM_SEARCH_TIMEOUT", 20.0)

    # ---- 阶段阈值 ----
    PRD_READY_SCORE: int = _i("PM_PRD_READY_SCORE", 72)


settings = Settings()
settings.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
settings.WORKSPACE.mkdir(parents=True, exist_ok=True)

STAGES = ["discovery", "prd", "blueprint", "aligned", "execute", "done"]

STAGE_LABELS = {
    "discovery": "需求澄清",
    "prd": "PRD 成稿",
    "blueprint": "方案与选型",
    "aligned": "对齐确认",
    "execute": "落地执行",
    "done": "已交付",
}
