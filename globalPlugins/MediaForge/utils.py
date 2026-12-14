# -*- coding: UTF-8 -*-

import os
import re
import shutil
from typing import Tuple
from urllib.parse import urlparse


INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitizeFilename(name: str, fallback: str = "media") -> str:
	"""Membersihkan string agar aman dipakai sebagai nama berkas atau folder di Windows."""
	if not name or not isinstance(name, str):
		return fallback
	cleaned = INVALID_FILENAME_CHARS_RE.sub("_", name).strip().strip(".")
	cleaned = re.sub(r"\s+", " ", cleaned)
	return cleaned if cleaned else fallback


def hasEnoughDiskSpace(targetDir: str, minFreeBytes: int = 50 * 1024 * 1024) -> Tuple[bool, str]:
	"""Memeriksa apakah ruang kosong disk pada folder tujuan mencukupi (minimal 50 MB)."""
	try:
		checkPath = targetDir
		while checkPath and not os.path.exists(checkPath):
			parent = os.path.dirname(checkPath)
			if parent == checkPath:
				break
			checkPath = parent
		if not checkPath or not os.path.exists(checkPath):
			return True, ""
		usage = shutil.disk_usage(checkPath)
		if usage.free < minFreeBytes:
			return False, "Ruang penyimpanan pada drive tujuan hampir penuh (kurang dari 50 MB)."
		return True, ""
	except Exception:
		return True, ""


def validateMediaUrl(url: str) -> Tuple[bool, str]:
	"""Memvalidasi URL media HTTP/HTTPS agar aman diteruskan ke yt-dlp dari berbagai platform."""
	if not url or not isinstance(url, str):
		return False, "URL media belum diisi."

	cleaned = url.strip()
	if not cleaned:
		return False, "URL media belum diisi."

	if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
		return False, "URL mengandung karakter tidak valid."

	if cleaned.startswith("-"):
		return False, "Format URL tidak valid."

	if "://" not in cleaned:
		cleaned = f"https://{cleaned}"

	try:
		parsed = urlparse(cleaned)
	except Exception:
		return False, "Format URL tidak dapat dikenali."

	if parsed.scheme.lower() not in ("http", "https"):
		return False, "URL harus menggunakan protokol http atau https."

	host = (parsed.hostname or "").strip().lower()
	if not host or "." not in host:
		return False, "Alamat situs pada URL tidak valid."

	return True, cleaned


def validateYouTubeUrl(url: str) -> Tuple[bool, str]:
	"""Alias kompatibilitas untuk kode lama; memvalidasi URL media secara umum."""
	return validateMediaUrl(url)