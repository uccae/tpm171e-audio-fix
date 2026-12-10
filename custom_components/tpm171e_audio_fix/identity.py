"""Private persistent RSA identity and a crash recovery journal."""

import asyncio
import os
import stat
from pathlib import Path

from homeassistant.helpers.storage import STORAGE_DIR
from homeassistant.util.file import write_utf8_file_atomic

from .const import DOMAIN


def _load_key(path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    try:
        # A corrupt key must remain visible for repair instead of rotating silently.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        write_utf8_file_atomic(path, pem, private=True, mode="wb")
        return key
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("The ADB identity must be a regular file")
        os.fchmod(file.fileno(), 0o600)
        pem = file.read(8193)
    key = serialization.load_pem_private_key(pem, password=None)
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size != 2048:
        raise ValueError("Invalid ADB RSA identity")
    return key


async def async_identity(hass):
    """Share one load or creation across runtime entries and config flows."""
    name = f"{DOMAIN}_identity"
    if (task := hass.data.get(name)) is None:
        task = hass.async_add_executor_job(
            _load_key, hass.config.path(STORAGE_DIR, f"{DOMAIN}.adbkey")
        )
        hass.data[name] = task
    try:
        return await asyncio.shield(task)
    except Exception:
        if hass.data.get(name) is task:
            hass.data.pop(name)
        raise


def journal_path(hass, entry_id):
    return hass.config.path(STORAGE_DIR, f"{DOMAIN}_{entry_id}.cli")


def journal_pending(path):
    try:
        return Path(path).read_text(encoding="ascii") != "0"
    except FileNotFoundError:
        return False


def _write_journal(path, pending):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    write_utf8_file_atomic(path, "1" if pending else "0", private=True)


async def async_write_journal(hass, path, pending):
    await hass.async_add_executor_job(_write_journal, path, pending)
