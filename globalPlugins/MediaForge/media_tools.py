# -*- coding: UTF-8 -*-

import os
import re
import subprocess
import threading
from dataclasses import dataclass
from typing import Callable, Optional
from logHandler import log

from . import config_manager
from . import downloader
from .process_manager import SubprocessController, buildHiddenStartupInfo
from .utils import hasEnoughDiskSpace, sanitizeFilename


TIME_PATTERN_RE = re.compile(r"^(?:(\d{1,2}):)?([0-5]?\d):([0-5]?\d)(?:\.(\d+))?$")


@dataclass
class MediaToolResult:
	"""Store the outcome of an FFmpeg audio/video utility task."""
	success: bool
	cancelled: bool = False
	message: str = ""
	outputPath: str = ""


def parseTimeToSeconds(rawTime: str) -> Optional[float]:
	"""Parse 'MM:SS', 'HH:MM:SS', or seconds string into float seconds."""
	if not rawTime or not isinstance(rawTime, str):
		return None
	cleaned = rawTime.strip()
	if not cleaned:
		return None

	try:
		val = float(cleaned)
		if val >= 0:
			return val
		return None
	except ValueError:
		pass

	match = TIME_PATTERN_RE.match(cleaned)
	if not match:
		return None

	hours = int(match.group(1) or 0)
	minutes = int(match.group(2) or 0)
	seconds = int(match.group(3) or 0)
	millis = float(f"0.{match.group(4)}") if match.group(4) else 0.0
	return hours * 3600 + minutes * 60 + seconds + millis


def formatSecondsForFfmpeg(seconds: float) -> str:
	"""Format seconds into an FFmpeg-safe timestamp string."""
	return f"{max(0.0, seconds):.3f}"


def getDefaultToolsOutputDir(baseDir: Optional[str] = None) -> str:
	"""Return the default output folder for media utility files."""
	rootDir, _, _ = downloader.ensureDefaultDownloadFolders(baseDir)
	toolsDir = os.path.join(rootDir, "tools")
	os.makedirs(toolsDir, exist_ok=True)
	return toolsDir


class MediaProcessor:
	"""Execute audio and video utilities using FFmpeg."""

	def processMedia(
		self,
		inputPath: str,
		operation: str,
		outputDir: str,
		cancelEvent: threading.Event,
		controller: SubprocessController,
		onProgress: Optional[Callable[[float, str], None]] = None,
		extractFormat: str = "mp3",
		startTimeText: str = "",
		endTimeText: str = "",
		bitrate: str = "192k",
	) -> MediaToolResult:
		"""Run operation: 'extract_audio', 'trim', 'normalize', or 'bitrate'."""
		cleanInput = (inputPath or "").strip().strip('"')
		if not cleanInput or not os.path.isfile(cleanInput):
			return MediaToolResult(
				success=False,
				message="Source media file not found. Select a valid media file first.",
			)

		if cancelEvent.is_set() or controller.isCancelled:
			return MediaToolResult(success=False, cancelled=True, message="Process cancelled before starting.")

		ffmpegExe = downloader.resolveExecutable("ffmpeg", config_manager.getToolPath("ffmpegPath"))
		if not ffmpegExe:
			return MediaToolResult(
				success=False,
				message="FFmpeg was not found. Make sure FFmpeg is available in bin, system PATH, or config.",
			)

		cleanOutputDir = (outputDir or "").strip() or getDefaultToolsOutputDir()
		try:
			os.makedirs(cleanOutputDir, exist_ok=True)
		except OSError:
			log.error("MediaForge: failed to create media tools output directory", exc_info=True)
			return MediaToolResult(success=False, message="Cannot create or access the output folder.")

		spaceOk, spaceMsg = hasEnoughDiskSpace(cleanOutputDir)
		if not spaceOk:
			return MediaToolResult(success=False, message=spaceMsg)

		baseName = sanitizeFilename(os.path.splitext(os.path.basename(cleanInput))[0], fallback="media")
		origExt = os.path.splitext(cleanInput)[1].lower() or ".mp4"
		cleanOp = (operation or "").strip().lower()

		cmd = [ffmpegExe, "-y", "-hide_banner", "-loglevel", "error", "-i", cleanInput]

		if cleanOp == "extract_audio":
			fmt = (extractFormat or "mp3").strip().lower()
			if fmt == "wav":
				outFile = os.path.join(cleanOutputDir, f"{baseName}_audio.wav")
				cmd.extend(["-vn", "-acodec", "pcm_s16le", "-ar", "44100", outFile])
			else:
				outFile = os.path.join(cleanOutputDir, f"{baseName}_audio.mp3")
				cmd.extend(["-vn", "-c:a", "libmp3lame", "-b:a", bitrate or "192k", outFile])

		elif cleanOp == "trim":
			startSec = parseTimeToSeconds(startTimeText)
			endSec = parseTimeToSeconds(endTimeText)
			if startSec is None or endSec is None:
				return MediaToolResult(
					success=False,
					message="Invalid time format. Use MM:SS, HH:MM:SS, or seconds.",
				)
			if endSec <= startSec:
				return MediaToolResult(
					success=False,
					message="End time must be greater than start time.",
				)
			durationSec = endSec - startSec
			outFile = os.path.join(cleanOutputDir, f"{baseName}_trimmed{origExt}")
			cmd = [
				ffmpegExe,
				"-y",
				"-hide_banner",
				"-loglevel",
				"error",
				"-ss",
				formatSecondsForFfmpeg(startSec),
				"-i",
				cleanInput,
				"-t",
				formatSecondsForFfmpeg(durationSec),
			]
			if origExt in (".mp3", ".m4a", ".wav", ".ogg", ".flac"):
				cmd.extend(["-c:a", "copy", outFile])
			else:
				cmd.extend(["-c:v", "libx264", "-preset", "fast", "-crf", "23", "-c:a", "aac", "-b:a", "192k", outFile])

		elif cleanOp == "normalize":
			outExt = origExt if origExt in (".mp3", ".m4a", ".wav", ".ogg", ".flac", ".mp4", ".mkv") else ".mp3"
			outFile = os.path.join(cleanOutputDir, f"{baseName}_normalized{outExt}")
			if outExt in (".mp4", ".mkv"):
				cmd.extend(["-c:v", "copy", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", outFile])
			elif outExt == ".wav":
				cmd.extend(["-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-acodec", "pcm_s16le", outFile])
			else:
				cmd.extend(["-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:a", "libmp3lame", "-b:a", bitrate or "192k", outFile])

		elif cleanOp == "bitrate":
			cleanBr = (bitrate or "192k").strip().lower()
			outFile = os.path.join(cleanOutputDir, f"{baseName}_{cleanBr}.mp3")
			cmd.extend(["-vn", "-c:a", "libmp3lame", "-b:a", cleanBr, outFile])

		else:
			return MediaToolResult(success=False, message="Unknown media utility operation.")

		if onProgress is not None:
			onProgress(20.0, "Processing file with FFmpeg...")

		try:
			proc = subprocess.Popen(
				cmd,
				stdout=subprocess.PIPE,
				stderr=subprocess.PIPE,
				stdin=subprocess.DEVNULL,
				text=True,
				encoding="utf-8",
				errors="replace",
				startupinfo=buildHiddenStartupInfo(),
			)
		except OSError:
			log.error("MediaForge: failed to run FFmpeg for media utility", exc_info=True)
			return MediaToolResult(success=False, message="Unable to run FFmpeg on this device.")

		controller.attach(proc)
		try:
			_, stderrData = proc.communicate(timeout=300)
		except subprocess.TimeoutExpired:
			controller.cancel()
			return MediaToolResult(success=False, message="Media utility timed out and was stopped.")
		except Exception:
			log.error("MediaForge: error running FFmpeg process", exc_info=True)
			controller.cancel()
			return MediaToolResult(success=False, message="An error occurred while processing the media file.")
		finally:
			controller.detach()

		if cancelEvent.is_set() or controller.isCancelled:
			return MediaToolResult(success=False, cancelled=True, message="Media utility cancelled.")

		if proc.returncode != 0:
			log.debugWarning(f"MediaForge: FFmpeg utility failed code={proc.returncode}, err={stderrData}")
			return MediaToolResult(
				success=False,
				message="FFmpeg process failed. Check the source file, time format, or output path.",
			)

		if onProgress is not None:
			onProgress(100.0, "Done.")

		return MediaToolResult(
			success=True,
			message=f"Completed. File saved to: {outFile}",
			outputPath=outFile,
		)