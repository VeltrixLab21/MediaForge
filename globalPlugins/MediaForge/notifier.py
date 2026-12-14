# -*- coding: UTF-8 -*-

import time
from typing import Optional
from logHandler import log

try:
	import speech
except ImportError:
	speech = None

try:
	import ui
except ImportError:
	ui = None


class StatusNotifier:
	"""Announces status and throttled download progress updates to NVDA."""

	def __init__(self, progressIntervalSec: float = 1.5, minStepPercent: int = 10):
		self._progressIntervalSec = max(0.5, float(progressIntervalSec))
		self._minStepPercent = max(1, int(minStepPercent))
		self._lastAnnounceTime: float = 0.0
		self._lastAnnouncedBucket: int = -1

	def resetProgressState(self) -> None:
		"""Reset progress throttling state before a new operation."""
		self._lastAnnounceTime = 0.0
		self._lastAnnouncedBucket = -1

	def announce(self, message: str, priority: Optional[str] = None) -> None:
		"""Speak a message via NVDA without raising errors if speech/ui is unavailable."""
		if not message or not isinstance(message, str):
			return
		text = message.strip()
		if not text:
			return

		try:
			if ui is not None and hasattr(ui, "message"):
				ui.message(text)
			elif speech is not None and hasattr(speech, "speakMessage"):
				speech.speakMessage(text)
		except Exception:
			log.debugWarning("MediaForge: failed to announce message via NVDA", exc_info=True)

	def announceError(self, message: str) -> None:
		"""Announce an error or warning message clearly via NVDA."""
		text = (message or "").strip() or "An error occurred."
		self.announce(text)

	def announceProgress(self, percent: float, detail: str = "") -> None:
		"""Announce download progress at controlled intervals so NVDA is not flooded."""
		try:
			clamped = max(0, min(100, int(round(float(percent)))))
		except (TypeError, ValueError):
			return

		now = time.monotonic()
		bucket = clamped // self._minStepPercent

		isFinal = clamped >= 100
		timeElapsed = (now - self._lastAnnounceTime) >= self._progressIntervalSec
		bucketChanged = bucket != self._lastAnnouncedBucket and clamped > 0

		if isFinal or (timeElapsed and bucketChanged):
			self._lastAnnounceTime = now
			self._lastAnnouncedBucket = bucket
			if isFinal:
				msg = "Download complete, 100 percent."
			elif detail:
				msg = f"Download progress {clamped} percent, {detail}"
			else:
				msg = f"Download progress {clamped} percent."
			self.announce(msg)