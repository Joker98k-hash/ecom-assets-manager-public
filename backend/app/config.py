"""应用配置：数据目录、限制、认证与运行参数。"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_data_dir() -> Path:
    """Windows 默认 %LOCALAPPDATA%/EcomAssetManager/data，其他系统使用 XDG 目录。"""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "EcomAssetManager" / "data"
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / "EcomAssetManager" / "data"
    return Path.home() / ".local" / "share" / "EcomAssetManager" / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ECOM_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- 数据与运行 ----
    data_dir: Path | None = None
    host: str = "127.0.0.1"
    port: int = 8765
    frontend_dist: Path | None = None
    log_level: str = "INFO"

    # ---- 上传/图片限制 ----
    max_upload_bytes: int = 100 * 1024 * 1024
    max_batch_files: int = 200
    max_image_pixels: int = 100_000_000
    thumbnail_max_edge: int = 640
    thumbnail_quality: int = 82

    # ---- 分页 ----
    page_default_limit: int = 50
    page_max_limit: int = 100

    # ---- 计划/幂等/会话 ----
    plan_ttl_seconds: int = 900
    session_ttl_seconds: int = 12 * 3600
    nonce_ttl_seconds: int = 120

    # ---- 任务运行器 ----
    job_lease_seconds: int = 300
    job_poll_seconds: float = 1.0
    scheduler_interval_seconds: float = 30.0
    runner_enabled: bool = True

    # ---- 认证 ----
    # 仅测试环境允许通过环境变量注入 owner token（见 test_mode 校验）。
    test_mode: bool = False
    owner_token: str | None = None
    keyring_service: str = "ecom-assets"

    # ---- WPS ----
    wps_base_url: str = "https://openapi.wps.cn"
    wps_client_id: str | None = None
    wps_client_secret: str | None = None
    wps_redirect_uri: str | None = None
    wps_http_timeout: float = 20.0
    wps_max_retries: int = 3
    wps_rate_limit_per_second: float = 4.0

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        if value not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("backend must bind to loopback only (127.0.0.1)")
        return value

    @field_validator("owner_token")
    @classmethod
    def _token_requires_test_mode(cls, value: str | None, info) -> str | None:
        if value is not None and not info.data.get("test_mode", False):
            raise ValueError("ECOM_OWNER_TOKEN is only accepted with ECOM_TEST_MODE=1")
        return value

    # ---- 派生路径 ----
    @property
    def root(self) -> Path:
        return self.data_dir if self.data_dir is not None else default_data_dir()

    @property
    def db_path(self) -> Path:
        return self.root / "db" / "app.sqlite3"

    @property
    def originals_dir(self) -> Path:
        return self.root / "originals"

    @property
    def thumbnails_dir(self) -> Path:
        return self.root / "thumbnails"

    @property
    def tmp_dir(self) -> Path:
        return self.root / "tmp"

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    @property
    def backups_dir(self) -> Path:
        return self.root / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def config_path(self) -> Path:
        return self.root / "config.json"

    @property
    def database_url(self) -> str:
        return f"sqlite+pysqlite:///{self.db_path.as_posix()}"

    def ensure_dirs(self) -> None:
        for path in (
            self.root,
            self.db_path.parent,
            self.originals_dir,
            self.thumbnails_dir,
            self.tmp_dir,
            self.exports_dir,
            self.backups_dir,
            self.logs_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def ensure_no_shared_network_path(self) -> None:
        """防止 SQLite 放在 UNC/网络共享路径（方案 1.1 要求）。"""
        raw = str(self.root)
        if raw.startswith("\\\\"):
            raise RuntimeError("data directory must be on a local disk, not a network share")


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings_for_tests() -> None:
    global _settings
    _settings = None


def build_settings(**overrides) -> Settings:
    """测试辅助：构造独立 Settings（不污染全局单例）。"""
    return Settings(**overrides)
