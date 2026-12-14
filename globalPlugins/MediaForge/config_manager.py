# -*- coding: UTF-8 -*-

import config
from logHandler import log

from . import downloader


CONFIG_SECTION = "MediaForge"


def ensureConfigSpec() -> None:
	"""Register default configuration specification for MediaForge in NVDA config."""
	spec = {
		"downloadDir": 'string(default="")',
		"defaultFormat": 'string(default="mp4")',
		"ytDlpPath": 'string(default="")',
		"ffmpegPath": 'string(default="")',
	}
	try:
		if CONFIG_SECTION not in config.conf.spec:
			config.conf.spec[CONFIG_SECTION] = spec
	except Exception:
		log.debugWarning("MediaForge: failed to register config spec", exc_info=True)


def _getSection():
	ensureConfigSpec()
	try:
		return config.conf[CONFIG_SECTION]
	except Exception:
		return {}


def getDownloadDir() -> str:
	"""Return configured output folder or default Downloads\\MediaForge."""
	section = _getSection()
	raw = str(section.get("downloadDir") or "").strip()
	if not raw:
		return downloader.getDefaultBaseDownloadDir()
	return raw


def setDownloadDir(path: str) -> None:
	"""Save output folder path to configuration."""
	section = _getSection()
	try:
		section["downloadDir"] = (path or "").strip()
	except Exception:
		log.debugWarning("MediaForge: failed to save downloadDir", exc_info=True)


def getDefaultFormat() -> str:
	"""Return default download format ('mp4' or 'mp3')."""
	section = _getSection()
	fmt = str(section.get("defaultFormat") or "mp4").strip().lower()
	return fmt if fmt in ("mp4", "mp3") else "mp4"


def setDefaultFormat(fmt: str) -> None:
	"""Save default download format ('mp4' or 'mp3')."""
	clean = (fmt or "mp4").strip().lower()
	if clean not in ("mp4", "mp3"):
		clean = "mp4"
	section = _getSection()
	try:
		section["defaultFormat"] = clean
	except Exception:
		log.debugWarning("MediaForge: failed to save defaultFormat", exc_info=True)


def getToolPath(key: str) -> str:
	"""Return custom executable path ('ytDlpPath' or 'ffmpegPath') if configured."""
	if key not in ("ytDlpPath", "ffmpegPath"):
		return ""
	section = _getSection()
	return str(section.get(key) or "").strip()


def saveConfig() -> None:
	"""Persist NVDA configuration changes if supported."""
	try:
		if hasattr(config.conf, "write"):
			config.conf.write()
	except Exception:
		log.debugWarning("MediaForge: failed to write NVDA config", exc_info=True)