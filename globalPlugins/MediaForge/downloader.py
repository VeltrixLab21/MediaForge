# -*- coding: UTF-8 -*-

import json
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from typing import Callable, List, Optional
from logHandler import log

from . import config_manager
from .process_manager import SubprocessController, buildHiddenStartupInfo
from .utils import hasEnoughDiskSpace, sanitizeFilename, validateMediaUrl


PROGRESS_RE = re.compile(r"\[download\]\s+(\d{1,3}(?:\.\d+)?)%")
PLAYLIST_ITEM_RE = re.compile(r"\[download\]\s+Downloading item\s+(\d+)\s+of\s+(\d+)", re.IGNORECASE)

VIDEO_QUALITY_MAP = {
	"best": ("bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b", None),
	"1080p": ("bv*[ext=mp4][height<=1080]+ba[ext=m4a]/b[ext=mp4][height<=1080]/bv*[height<=1080]+ba/b", 1080),
	"720p": ("bv*[ext=mp4][height<=720]+ba[ext=m4a]/b[ext=mp4][height<=720]/bv*[height<=720]+ba/b", 720),
	"480p": ("bv*[ext=mp4][height<=480]+ba[ext=m4a]/b[ext=mp4][height<=480]/bv*[height<=480]+ba/b", 480),
}

AUDIO_QUALITY_MAP = {
	"320k": "0",
	"192k": "2",
	"128k": "5",
}


def getDefaultBaseDownloadDir() -> str:
	"""Return the default output directory under Downloads\\MediaForge."""
	userProfile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
	downloadsDir = os.path.join(userProfile, "Downloads")
	if not os.path.isdir(downloadsDir):
		downloadsDir = userProfile
	return os.path.join(downloadsDir, "MediaForge")


def ensureDefaultDownloadFolders(baseDir: Optional[str] = None) -> tuple[str, str, str]:
	"""Create the main MediaForge folder and 'video' and 'audio' subfolders if missing."""
	rootDir = (baseDir or "").strip() or getDefaultBaseDownloadDir()
	videoDir = os.path.join(rootDir, "video")
	audioDir = os.path.join(rootDir, "audio")
	os.makedirs(videoDir, exist_ok=True)
	os.makedirs(audioDir, exist_ok=True)
	return rootDir, videoDir, audioDir


def resolveFormatOutputDir(baseDir: str, fmt: str) -> str:
	"""Resolve 'video' (for mp4) or 'audio' (for mp3) subfolder inside MediaForge output directory."""
	defaultRoot = getDefaultBaseDownloadDir()
	cleanBase = (baseDir or "").strip() or defaultRoot
	subName = "audio" if (fmt or "").strip().lower() == "mp3" else "video"

	normBase = os.path.normpath(cleanBase)
	leafName = os.path.basename(normBase).lower()

	if leafName in ("video", "audio"):
		parentDir = os.path.dirname(normBase)
		targetDir = os.path.join(parentDir, subName) if parentDir else os.path.join(defaultRoot, subName)
	elif leafName == "mediaforge":
		targetDir = os.path.join(normBase, subName)
	else:
		userProfile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
		downloadsRoot = os.path.normpath(os.path.join(userProfile, "Downloads"))
		if normBase.lower() == downloadsRoot.lower():
			targetDir = os.path.join(defaultRoot, subName)
		else:
			targetDir = os.path.join(normBase, subName)

	os.makedirs(targetDir, exist_ok=True)
	return targetDir


@dataclass
class VideoMetadata:
	"""Store summary metadata for a single media item or playlist."""
	title: str
	durationText: str
	uploader: str
	rawUrl: str
	isPlaylist: bool = False
	itemCount: int = 1


@dataclass
class DownloadResult:
	"""Store the outcome of metadata inspection or media download."""
	success: bool
	cancelled: bool = False
	message: str = ""
	outputPath: str = ""
	metadata: Optional[VideoMetadata] = None


def formatDuration(seconds: Optional[int]) -> str:
	"""Convert duration in seconds into HH:MM:SS or MM:SS."""
	if seconds is None:
		return "Unknown"
	try:
		total = int(seconds)
	except (TypeError, ValueError):
		return "Unknown"
	if total < 0:
		return "Unknown"

	hours = total // 3600
	minutes = (total % 3600) // 60
	secs = total % 60
	if hours > 0:
		return f"{hours:02d}:{minutes:02d}:{secs:02d}"
	return f"{minutes:02d}:{secs:02d}"


def _candidateExeNames(toolName: str) -> List[str]:
	"""Return standard and fallback executable filenames for a tool."""
	clean = (toolName or "").strip()
	lower = clean.lower()
	if os.name != "nt":
		return [clean] if clean else []

	if lower in ("yt-dlp", "yt-dlp.exe", "yt dlp", "yt dlp.exe"):
		return ["yt-dlp.exe", "yt dlp.exe", "yt-dlp", "yt dlp"]
	if lower in ("ffmpeg", "ffmpeg.exe", "fmpeg", "fmpeg.exe"):
		return ["ffmpeg.exe", "fmpeg.exe", "ffmpeg", "fmpeg"]

	if lower.endswith(".exe"):
		return [clean, clean[:-4]]
	return [f"{clean}.exe", clean]


def resolveExecutable(toolName: str, configuredPath: str = "") -> Optional[str]:
	"""Locate an executable ('yt-dlp' or 'ffmpeg') from config, %LOCALAPPDATA%, user dir, add-on bin, or PATH."""
	if configuredPath and configuredPath.strip():
		expandedCfg = os.path.expandvars(os.path.expanduser(configuredPath.strip().strip('"')))
		if os.path.isfile(expandedCfg):
			return expandedCfg

	exeNames = _candidateExeNames(toolName)
	searchDirs: List[str] = []

	localAppData = os.environ.get("LOCALAPPDATA") or ""
	if not localAppData:
		expandedLocal = os.path.expandvars(r"%LOCALAPPDATA%")
		if expandedLocal and "LOCALAPPDATA" not in expandedLocal:
			localAppData = expandedLocal
	if localAppData:
		searchDirs.append(os.path.join(localAppData, "MediaForge", "bin"))

	userProfile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
	if userProfile:
		searchDirs.append(os.path.join(userProfile, "MediaForge", "bin"))

	addonDir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
	searchDirs.append(os.path.join(addonDir, "bin"))

	for folder in searchDirs:
		if not folder or not os.path.isdir(folder):
			continue
		for exeName in exeNames:
			candidate = os.path.join(folder, exeName)
			if os.path.isfile(candidate):
				return candidate

	for exeName in exeNames:
		foundInPath = shutil.which(exeName)
		if foundInPath:
			return foundInPath

	return None


def classifyErrorMessage(stderrText: str, stdoutText: str = "", returnCode: Optional[int] = None) -> str:
	"""Translate external process errors into clear, safe user messages."""
	combined = f"{stderrText}\n{stdoutText}".lower()

	if any(token in combined for token in (
		"unsupported url", "no suitable extractor",
	)):
		return "This site or link format is not supported by yt-dlp."

	if any(token in combined for token in (
		"private video", "this video is private", "sign in to confirm your age",
		"members-only", "video unavailable", "this video is not available",
		"has been removed by the uploader", "copyright claim", "login required",
	)):
		return "The media is unavailable, private, requires login, or has restricted access."

	if any(token in combined for token in (
		"unable to download webpage", "name or service not known",
		"temporary failure in name resolution", "getaddrinfo failed",
		"network is unreachable", "connection reset", "timed out", "read timed out",
		"urlopen error",
	)):
		return "Network connection lost or server did not respond. Check your connection and try again."

	if any(token in combined for token in (
		"ffmpeg not found", "ffprobe not found", "postprocessing: ffmpeg",
		"no such file or directory: 'ffmpeg'",
	)):
		return "FFmpeg was not found. Make sure FFmpeg is available for media processing or MP3 conversion."

	if any(token in combined for token in (
		"no space left on device", "not enough space", "disk full",
	)):
		return "Not enough disk space in the target folder."

	if returnCode is not None and returnCode != 0:
		return "Download failed. Please check the media link and your network connection."

	return "An error occurred while processing the media request."


class YouTubeDownloader:
	"""Handle multi-source and playlist metadata inspection and MP4/MP3 downloading."""

	def fetchMetadata(
		self,
		url: str,
		cancelEvent: threading.Event,
		controller: SubprocessController,
		isPlaylist: bool = False,
	) -> DownloadResult:
		"""Fetch single media metadata or playlist summary before downloading."""
		isValid, normalizedOrErr = validateMediaUrl(url)
		if not isValid:
			return DownloadResult(success=False, message=normalizedOrErr)

		if cancelEvent.is_set() or controller.isCancelled:
			return DownloadResult(success=False, cancelled=True, message="Process cancelled by user.")

		ytDlpExe = resolveExecutable("yt-dlp", config_manager.getToolPath("ytDlpPath"))
		if not ytDlpExe:
			return DownloadResult(
				success=False,
				message="yt-dlp was not found. Configure its path or install yt-dlp on the system.",
			)

		cmd = [
			ytDlpExe,
			"--no-warnings",
			"--dump-single-json",
			"--skip-download",
		]
		if isPlaylist:
			cmd.extend(["--yes-playlist", "--flat-playlist"])
		else:
			cmd.append("--no-playlist")
		cmd.append(normalizedOrErr)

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
			log.error("MediaForge: failed to start yt-dlp for metadata", exc_info=True)
			return DownloadResult(success=False, message="Unable to run yt-dlp on this device.")

		controller.attach(proc)
		try:
			stdoutData, stderrData = proc.communicate(timeout=60 if isPlaylist else 45)
		except subprocess.TimeoutExpired:
			controller.cancel()
			return DownloadResult(success=False, message="Timed out while fetching media information.")
		except Exception:
			log.error("MediaForge: error reading media metadata", exc_info=True)
			return DownloadResult(success=False, message="Failed to fetch media information.")
		finally:
			controller.detach()

		if cancelEvent.is_set() or controller.isCancelled:
			return DownloadResult(success=False, cancelled=True, message="Media check cancelled.")

		if proc.returncode != 0 or not stdoutData.strip():
			log.debugWarning(f"MediaForge: metadata returncode={proc.returncode}, stderr={stderrData}")
			return DownloadResult(
				success=False,
				message=classifyErrorMessage(stderrData, stdoutData, proc.returncode),
			)

		try:
			info = json.loads(stdoutData.strip().splitlines()[-1])
		except (ValueError, IndexError):
			log.error("MediaForge: failed to parse metadata JSON from yt-dlp", exc_info=True)
			return DownloadResult(success=False, message="Media metadata format could not be read.")

		entries = info.get("entries")
		detectedPlaylist = isPlaylist and isinstance(entries, list)

		if detectedPlaylist:
			title = str(info.get("title") or "Untitled Playlist").strip()
			uploader = str(info.get("uploader") or info.get("channel") or "Unknown creator").strip()
			count = len(entries)
			meta = VideoMetadata(
				title=title,
				durationText=f"Playlist ({count} items)",
				uploader=uploader,
				rawUrl=normalizedOrErr,
				isPlaylist=True,
				itemCount=count,
			)
			return DownloadResult(
				success=True,
				message=f"Playlist found: {meta.title}, {count} items, by {meta.uploader}.",
				metadata=meta,
			)

		title = str(info.get("title") or "Title unavailable").strip()
		uploader = str(info.get("uploader") or info.get("channel") or "Unknown channel").strip()
		durationSec = info.get("duration")
		meta = VideoMetadata(
			title=title,
			durationText=formatDuration(durationSec),
			uploader=uploader,
			rawUrl=normalizedOrErr,
			isPlaylist=False,
			itemCount=1,
		)
		return DownloadResult(
			success=True,
			message=f"Media found: {meta.title}, duration {meta.durationText}, uploader {meta.uploader}.",
			metadata=meta,
		)

	def downloadMedia(
		self,
		url: str,
		fmt: str,
		outputDir: str,
		cancelEvent: threading.Event,
		controller: SubprocessController,
		onProgress: Optional[Callable[[float, str], None]] = None,
		quality: str = "best",
		isPlaylist: bool = False,
	) -> DownloadResult:
		"""Download a single media item or full playlist in 'mp4' or 'mp3' format."""
		isValid, normalizedOrErr = validateMediaUrl(url)
		if not isValid:
			return DownloadResult(success=False, message=normalizedOrErr)

		normalizedFmt = (fmt or "").strip().lower()
		if normalizedFmt not in ("mp4", "mp3"):
			return DownloadResult(success=False, message="Download format must be MP4 or MP3.")

		if not outputDir or not isinstance(outputDir, str) or not outputDir.strip():
			return DownloadResult(success=False, message="Output folder is not specified.")

		cleanOutputDir = outputDir.strip()

		try:
			targetOutputDir = resolveFormatOutputDir(cleanOutputDir, normalizedFmt)
		except OSError:
			log.error("MediaForge: failed to create download subfolder", exc_info=True)
			return DownloadResult(success=False, message="Cannot create or access the output folder.")

		spaceOk, spaceMsg = hasEnoughDiskSpace(targetOutputDir)
		if not spaceOk:
			return DownloadResult(success=False, message=spaceMsg)

		if cancelEvent.is_set() or controller.isCancelled:
			return DownloadResult(success=False, cancelled=True, message="Download cancelled before starting.")

		ytDlpExe = resolveExecutable("yt-dlp", config_manager.getToolPath("ytDlpPath"))
		if not ytDlpExe:
			return DownloadResult(
				success=False,
				message="yt-dlp was not found. Configure its path or install yt-dlp on the system.",
			)

		ffmpegExe = resolveExecutable("ffmpeg", config_manager.getToolPath("ffmpegPath"))
		if normalizedFmt == "mp3" and not ffmpegExe:
			return DownloadResult(
				success=False,
				message="FFmpeg was not found. MP3 format requires FFmpeg for audio conversion.",
			)

		if isPlaylist:
			outputTemplate = os.path.join(
				targetOutputDir,
				"%(playlist_title,playlist_id|Playlist)s",
				"%(playlist_index)02d - %(title).90B [%(id)s].%(ext)s",
			)
		else:
			outputTemplate = os.path.join(targetOutputDir, "%(title).100B [%(id)s].%(ext)s")

		cmd = [
			ytDlpExe,
			"--yes-playlist" if isPlaylist else "--no-playlist",
			"--no-warnings",
			"--newline",
			"-o",
			outputTemplate,
		]

		if isPlaylist:
			cmd.append("--ignore-errors")

		if ffmpegExe:
			ffmpegDir = os.path.dirname(ffmpegExe)
			if ffmpegDir:
				cmd.extend(["--ffmpeg-location", ffmpegDir])

		cleanQuality = (quality or "").strip().lower()
		if normalizedFmt == "mp4":
			fmtSelector, maxHeight = VIDEO_QUALITY_MAP.get(cleanQuality, VIDEO_QUALITY_MAP["best"])
			cmd.extend([
				"-f",
				fmtSelector,
				"--merge-output-format",
				"mp4",
			])
			if maxHeight is not None:
				cmd.extend(["-S", f"res:{maxHeight},ext:mp4:m4a"])
		else:
			audioQualityArg = AUDIO_QUALITY_MAP.get(cleanQuality, "0")
			cmd.extend([
				"-x",
				"--audio-format",
				"mp3",
				"--audio-quality",
				audioQualityArg,
			])

		cmd.append(normalizedOrErr)

		try:
			proc = subprocess.Popen(
				cmd,
				stdout=subprocess.PIPE,
				stderr=subprocess.STDOUT,
				stdin=subprocess.DEVNULL,
				text=True,
				encoding="utf-8",
				errors="replace",
				bufsize=1,
				startupinfo=buildHiddenStartupInfo(),
			)
		except OSError:
			log.error("MediaForge: failed to start yt-dlp subprocess", exc_info=True)
			return DownloadResult(success=False, message="Unable to start the download process.")

		controller.attach(proc)
		collectedLines = []
		lastPercent = 0.0
		playlistProgressPrefix = ""

		try:
			if proc.stdout is not None:
				for rawLine in proc.stdout:
					if cancelEvent.is_set() or controller.isCancelled:
						controller.cancel()
						break

					line = rawLine.strip()
					if not line:
						continue
					collectedLines.append(line)
					if len(collectedLines) > 80:
						collectedLines.pop(0)

					itemMatch = PLAYLIST_ITEM_RE.search(line)
					if itemMatch:
						playlistProgressPrefix = f"Item {itemMatch.group(1)}/{itemMatch.group(2)} - "

					match = PROGRESS_RE.search(line)
					if match:
						try:
							pct = float(match.group(1))
							lastPercent = pct
							if onProgress is not None:
								onProgress(pct, f"{playlistProgressPrefix}{normalizedFmt.upper()} format.")
						except ValueError:
							pass

			proc.wait(timeout=10)
		except subprocess.TimeoutExpired:
			controller.cancel()
			return DownloadResult(success=False, message="Download process stopped responding and was terminated.")
		except Exception:
			log.error("MediaForge: error during download process", exc_info=True)
			controller.cancel()
			return DownloadResult(success=False, message="An error occurred while downloading media.")
		finally:
			controller.detach()

		if cancelEvent.is_set() or controller.isCancelled:
			return DownloadResult(
				success=False,
				cancelled=True,
				message="Download cancelled by user.",
			)

		joinedOutput = "\n".join(collectedLines)
		if proc.returncode != 0 and not isPlaylist:
			log.debugWarning(f"MediaForge: download failed returncode={proc.returncode}, lastPct={lastPercent}")
			return DownloadResult(
				success=False,
				message=classifyErrorMessage(joinedOutput, "", proc.returncode),
			)

		if onProgress is not None:
			onProgress(100.0, "Done.")

		safeSubfolderLabel = sanitizeFilename(os.path.basename(targetOutputDir) or normalizedFmt)
		if isPlaylist:
			return DownloadResult(
				success=True,
				message=f"Playlist {normalizedFmt.upper()} download finished in folder {safeSubfolderLabel}.",
				outputPath=targetOutputDir,
			)

		return DownloadResult(
			success=True,
			message=f"{normalizedFmt.upper()} download saved to subfolder {safeSubfolderLabel}.",
			outputPath=targetOutputDir,
		)