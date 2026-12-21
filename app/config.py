import re
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, quote, urlparse

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_YANDEX_CLOUD_FOLDER_ID = "b1gepl5pmqr8f7hbu3bj"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    telegram_bot_token: str = ""
    telegram_proxy_url: str = ""
    telegram_proxy_ssh_tunnel: bool = False
    telegram_update_transport: Literal["webhook", "polling"] = "webhook"
    telegram_ingress_redis_url: str = "redis://redis:6379/0"
    app_env: Literal["development", "production", "test"] = Field(
        default="development", validation_alias=AliasChoices("APP_ENV", "ENV")
    )
    build_version: str = "dev"
    database_url: str = "postgresql+asyncpg://helper:helper@localhost:5433/women_help"
    llm_enabled: bool = True
    llm_provider: Literal["yandex", "timeweb"] = "yandex"
    timeweb_ai_api_key: str = ""
    timeweb_ai_model: str = ""
    support_prompt_dir: Path | None = None
    yandex_ai_api_key: str = ""
    yandex_cloud_folder_id: str = DEFAULT_YANDEX_CLOUD_FOLDER_ID
    yandex_ai_model: str = "qwen3.6-35b-a3b"
    identity_hash_key: str = "women-help-mvp"
    followup_delay_seconds: int = Field(default=7 * 24 * 60 * 60, ge=1)
    followup_reminder_seconds: int = Field(default=48 * 60 * 60, ge=1)
    message_retention_days: int = Field(default=30, ge=1)
    worker_poll_seconds: int = Field(default=15, ge=1)
    chatwoot_base_url: str = ""
    chatwoot_account_id: int = Field(default=0, ge=0)
    chatwoot_read_token: str = ""
    chatwoot_bot_token: str = ""
    chatwoot_fast_buttons: bool = False
    chatwoot_handoff_sla_enabled: bool = False
    chatwoot_sla_coordinator_id: int = Field(default=0, ge=0)
    chatwoot_monitor_telegram_id: int = Field(default=0, ge=0)
    chatwoot_webhook_secret: str = ""
    chatwoot_webhook_hmac_secret: str = ""
    chatwoot_duty_team_id: int = Field(default=0, ge=0)
    chatwoot_listen_host: str = "0.0.0.0"
    chatwoot_listen_port: int = Field(default=8080, ge=1, le=65535)
    chatwoot_tls_cert_file: str = ""
    chatwoot_tls_key_file: str = ""
    certificate_database_host: str = "postgres"
    certificate_database_port: int = Field(default=5432, ge=1, le=65535)
    certificate_database_user: str = "chatwoot"
    certificate_database_name: str = "chatwoot"
    certificate_database_sslmode: Literal[
        "", "disable", "allow", "prefer", "require", "verify-ca", "verify-full"
    ] = ""
    certificate_database_password: str = ""
    certificate_identity_key: str = ""
    certificate_s3_endpoint: str = "https://storage.yandexcloud.net"
    certificate_s3_region: str = "ru-central1"
    certificate_s3_bucket: str = ""
    certificate_s3_access_key_id: str = ""
    certificate_s3_secret_access_key: str = ""
    certificate_admin_bot_token: str = ""
    certificate_admin_bootstrap_owner_ids: str = ""
    certificate_admin_bootstrap_username: str = ""
    certificate_admin_invite_ttl_hours: int = Field(default=24, ge=1, le=168)
    certificate_admin_batch_ttl_hours: int = Field(default=24, ge=1, le=168)

    def certificate_admin_owner_ids(self) -> tuple[int, ...]:
        values: list[int] = []
        for raw in self.certificate_admin_bootstrap_owner_ids.split(","):
            value = raw.strip()
            if not value:
                continue
            if not value.isascii() or not value.isdigit() or int(value) <= 0:
                raise ValueError("CERTIFICATE_ADMIN_BOOTSTRAP_OWNER_IDS must contain positive IDs")
            values.append(int(value))
        return tuple(dict.fromkeys(values))

    def certificate_admin_username(self) -> str | None:
        value = self.certificate_admin_bootstrap_username.strip().removeprefix("@").lower()
        if not value:
            return None
        if not re.fullmatch(r"[a-z0-9_]{5,32}", value):
            raise ValueError("CERTIFICATE_ADMIN_BOOTSTRAP_USERNAME is invalid")
        return value

    def certificate_s3_configuration_error(self) -> str | None:
        required = {
            "CERTIFICATE_S3_ENDPOINT": self.certificate_s3_endpoint,
            "CERTIFICATE_S3_REGION": self.certificate_s3_region,
            "CERTIFICATE_S3_BUCKET": self.certificate_s3_bucket,
            "CERTIFICATE_S3_ACCESS_KEY_ID": self.certificate_s3_access_key_id,
            "CERTIFICATE_S3_SECRET_ACCESS_KEY": self.certificate_s3_secret_access_key,
        }
        missing = [name for name, value in required.items() if not value]
        return f"missing certificate S3 configuration: {', '.join(missing)}" if missing else None

    @field_validator("yandex_cloud_folder_id", mode="before")
    @classmethod
    def blank_folder_id_uses_project_default(cls, value: object) -> object:
        return DEFAULT_YANDEX_CLOUD_FOLDER_ID if value == "" else value

    def resolved_telegram_proxy_url(self) -> str | None:
        """Return an aiogram-compatible HTTP(S)/SOCKS proxy URL.

        `tg://proxy` is an MTProto link for Telegram client apps, not an HTTP
        proxy for Bot API. `tg://socks` can be safely converted to SOCKS5.
        """
        value = self.telegram_proxy_url.strip()
        if not value:
            return None

        parsed = urlparse(value)
        if parsed.scheme == "tg" and parsed.netloc == "socks":
            query = parse_qs(parsed.query)
            server = query.get("server", [""])[0]
            port = query.get("port", [""])[0]
            if not server or not port:
                raise ValueError("tg://socks must contain server and port.")
            username = query.get("user", [""])[0]
            password = query.get("pass", [""])[0]
            credentials = ""
            if username or password:
                credentials = f"{quote(username, safe='')}:{quote(password, safe='')}@"
            return f"socks5://{credentials}{server}:{port}"

        if parsed.scheme == "tg" and parsed.netloc == "proxy":
            raise ValueError(
                "tg://proxy is an MTProto proxy link. Use an HTTP(S), SOCKS4/5, or tg://socks URL."
            )
        if parsed.scheme not in {"http", "https", "socks4", "socks4a", "socks5"}:
            raise ValueError("TELEGRAM_PROXY_URL must use http(s), socks4(a), socks5, or tg://socks.")
        return value

    def runtime_label(self) -> str:
        return {
            "development": "локальная версия",
            "production": "серверная версия",
            "test": "тестовая версия",
        }[self.app_env]

    def chatwoot_configuration_error(self) -> str | None:
        required = {
            "CHATWOOT_BASE_URL": self.chatwoot_base_url,
            "CHATWOOT_ACCOUNT_ID": self.chatwoot_account_id,
            "CHATWOOT_READ_TOKEN": self.chatwoot_read_token,
            "CHATWOOT_BOT_TOKEN": self.chatwoot_bot_token,
            "CHATWOOT_WEBHOOK_SECRET": self.chatwoot_webhook_secret,
            "CHATWOOT_DUTY_TEAM_ID": self.chatwoot_duty_team_id,
        }
        if self.chatwoot_handoff_sla_enabled:
            required.update({
                "CHATWOOT_MONITOR_TELEGRAM_ID": self.chatwoot_monitor_telegram_id,
                "CHATWOOT_SLA_COORDINATOR_ID": self.chatwoot_sla_coordinator_id,
                "CHATWOOT_WEBHOOK_HMAC_SECRET": self.chatwoot_webhook_hmac_secret.strip(),
            })
        missing = [name for name, value in required.items() if not value]
        if missing:
            return f"missing Chatwoot configuration: {', '.join(missing)}"
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", self.chatwoot_webhook_secret):
            return "invalid CHATWOOT_WEBHOOK_SECRET"
        return None


settings = Settings()
