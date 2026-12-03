"""Async Telegram Bot and SMTP Email notification dispatcher."""

from __future__ import annotations

import asyncio
import logging
import smtplib
from email.message import EmailMessage
from typing import Any

import httpx

from app.config import Settings
from app.logging_config import register_masked_secrets
from app.services.event_bus import EventBus

logger = logging.getLogger(__name__)


class AlertService:
    """Sends real-time trading alerts via Telegram and/or Email."""

    def __init__(self, settings: Settings, bus: EventBus) -> None:
        self._bus = bus
        self.telegram_bot_token: str = settings.telegram_bot_token
        self.telegram_chat_id: str = settings.telegram_chat_id
        self.smtp_host: str = settings.smtp_host
        self.smtp_port: int = settings.smtp_port
        self.smtp_user: str = settings.smtp_user
        self.smtp_password: str = settings.smtp_password
        self.smtp_to_email: str = settings.smtp_to_email
        register_masked_secrets([self.telegram_bot_token, self.smtp_password])

    def update_channels(self, cfg: dict[str, Any]) -> None:
        if "telegram_bot_token" in cfg and cfg["telegram_bot_token"]:
            self.telegram_bot_token = str(cfg["telegram_bot_token"])
        if "telegram_chat_id" in cfg:
            self.telegram_chat_id = str(cfg["telegram_chat_id"])
        if "smtp_host" in cfg:
            self.smtp_host = str(cfg["smtp_host"])
        if "smtp_port" in cfg:
            self.smtp_port = int(cfg["smtp_port"])
        if "smtp_user" in cfg:
            self.smtp_user = str(cfg["smtp_user"])
        if "smtp_password" in cfg and cfg["smtp_password"]:
            self.smtp_password = str(cfg["smtp_password"])
        if "smtp_to_email" in cfg:
            self.smtp_to_email = str(cfg["smtp_to_email"])
        register_masked_secrets([self.telegram_bot_token, self.smtp_password])

    def get_public_config(self) -> dict[str, Any]:
        return {
            "telegram_configured": bool(self.telegram_bot_token and self.telegram_chat_id),
            "telegram_chat_id": self.telegram_chat_id,
            "smtp_configured": bool(self.smtp_host and self.smtp_user and self.smtp_to_email),
            "smtp_host": self.smtp_host,
            "smtp_port": self.smtp_port,
            "smtp_user": self.smtp_user,
            "smtp_to_email": self.smtp_to_email,
        }

    async def send_alert(self, category: str, message: str) -> dict[str, bool]:
        """Dispatch alert to all configured external channels without blocking trading."""
        text = f"[SahiQuant | {category}] {message}"
        results = {"telegram": False, "email": False}

        if self.telegram_bot_token and self.telegram_chat_id:
            try:
                url = f"https://api.telegram.org/bot{self.telegram_bot_token}/sendMessage"
                async with httpx.AsyncClient(timeout=8.0) as client:
                    resp = await client.post(
                        url, json={"chat_id": self.telegram_chat_id, "text": text}
                    )
                    results["telegram"] = resp.status_code == 200
            except Exception as exc:
                logger.warning("Telegram alert failed: %s", exc)

        if self.smtp_host and self.smtp_user and self.smtp_to_email:
            try:
                await asyncio.to_thread(self._send_email_sync, category, text)
                results["email"] = True
            except Exception as exc:
                logger.warning("Email alert failed: %s", exc)

        self._bus.emit_log("INFO", "ALERT", f"({category}) {message}")
        return results

    def _send_email_sync(self, subject_tag: str, body: str) -> None:
        msg = EmailMessage()
        msg["Subject"] = f"SahiQuant Alert: {subject_tag}"
        msg["From"] = self.smtp_user
        msg["To"] = self.smtp_to_email
        msg.set_content(body)
        with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=10) as server:
            server.starttls()
            if self.smtp_password:
                server.login(self.smtp_user, self.smtp_password)
            server.send_message(msg)
