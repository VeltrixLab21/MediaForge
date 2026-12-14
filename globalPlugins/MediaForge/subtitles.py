# -*- coding: UTF-8 -*-

import glob
import json
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Callable, List, Optional
from logHandler import log

from . import config_manager
from . import downloader
from .process_manager import SubprocessController, buildHiddenStartupInfo
from .utils import hasEnoughDiskSpace, validateMediaUrl


_SRT_INDEX_RE = re.compile(r"^\d+$")
_SRT_TIME_RE = re.compile(
	r"^\d{1,2}:\d{2}:\d{2}[,\.]\d{1,3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,\.]\d{1,3}"
)
_VTT_TIME_RE = re.compile(
	r"^(?:\d{1,2}:)?\d{2}:\d{2}[\.,]\d{1,3}\s*-->\s*(?:\d{1,2}:)?\d{2}:\d{2}[\.,]\d{1,3}"
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_VTT_STYLE_RE = re.compile(r"\{[^}]+\}")


def getDefaultSubtitlesOutputDir(baseDir: Optional[str] = None) -> str:
	"""Return default output directory for downloaded subtitles and transcripts."""
	rootDir, _, _ = downloader.ensureDefaultDownloadFolders(baseDir)
	subDir = os.path.join(rootDir, "subtitles")
	os.makedirs(subDir, exist_ok=True)
	return subDir


def convertCaptionToPlainText(captionPath: str, txtPath: str) -> bool:
	"""Convert an SRT or VTT caption file into a clean plain-text transcript."""
	if not captionPath or not os.path.isfile(captionPath):
		return False

	try:
		with open(captionPath, "r", encoding="utf-8", errors="replace") as f:
			rawLines = f.readlines()
	except OSError:
		log.debugWarning("MediaForge: failed to read downloaded caption file", exc_info=True)
		return False

	cleanedLines: List[str] = []
	prevLine = ""

	for raw in rawLines:
		line = raw.strip()
		if not line:
			continue
		upper = line.upper()
		if upper.startswith("WEBVTT") or upper.startswith("KIND:") or upper.startswith("LANGUAGE:"):
			continue
		if upper.startswith("NOTE") and (len(line) == 4 or line[4] in (" ", ":")):
			continue
		if upper.startswith("STYLE") or upper.startswith("REGION"):
			continue
		if _SRT_INDEX_RE.match(line):
			continue
		if _SRT_TIME_RE.match(line) or _VTT_TIME_RE.match(line):
			continue
		if "-->" in line and (":" in line):
			continue

		line = _VTT_STYLE_RE.sub("", line)
		line = _HTML_TAG_RE.sub("", line)
		line = re.sub(r"\s+", " ", line).strip()
		if not line:
			continue
		if line == prevLine:
			continue

		cleanedLines.append(line)
		prevLine = line

	if not cleanedLines:
		return False

	try:
		with open(txtPath, "w", encoding="utf-8") as out:
			out.write("\n".join(cleanedLines) + "\n")
		return True
	except OSError:
		log.debugWarning("MediaForge: failed to write transcript txt file", exc_info=True)
		return False


@dataclass
class SubtitleInspectionResult:
	"""Metadata and available subtitle/caption language codes for a media URL."""
	success: bool
	cancelled: bool = False
	message: str = ""
	title: str = ""
	uploader: str = ""
	languages: List[str] = field(default_factory=list)


@dataclass
class SubtitleDownloadResult:
	"""Outcome of a subtitle or transcript download operation."""
	success: bool
	cancelled: bool = False
	message: str = ""
	outputPath: str = ""
	savedFiles: List[str] = field(default_factory=list)


class SubtitleDownloader:
	"""Inspect and download subtitles or transcripts via yt-dlp."""

	def inspectSubtitles(
		self,
		url: str,
		cancelEvent: threading.Event,
		controller: SubprocessController,
	) -> SubtitleInspectionResult:
		"""Fetch media title, uploader, and available manual/automatic subtitle languages."""
		isValid, normalizedOrErr = validateMediaUrl(url)
		if not isValid:
			return SubtitleInspectionResult(success=False, message=normalizedOrErr)

		if cancelEvent.is_set() or controller.isCancelled:
			return SubtitleInspectionResult(success=False, cancelled=True, message="Process cancelled.")

		ytDlpExe = downloader.resolveExecutable("yt-dlp", config_manager.getToolPath("ytDlpPath"))
		if not ytDlpExe:
			return SubtitleInspectionResult(
				success=False,
				message="yt-dlp was not found. Configure its path or install yt-dlp on the system.",
			)

		cmd = [
			ytDlpExe,
			"--no-warnings",
			"--no-playlist",
			"--dump-single-json",
			"--skip-download",
			normalizedOrErr,
		]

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
			log.error("MediaForge: failed to start yt-dlp for subtitle inspection", exc_info=True)
			return SubtitleInspectionResult(success=False, message="Unable to run yt-dlp on this device.")

		controller.attach(proc)
		try:
			stdoutData, stderrData = proc.communicate(timeout=45)
		except subprocess.TimeoutExpired:
			controller.cancel()
			return SubtitleInspectionResult(success=False, message="Timed out while checking subtitles.")
		except Exception:
			log.error("MediaForge: error inspecting subtitles", exc_info=True)
			return SubtitleInspectionResult(success=False, message="Failed to inspect subtitles.")
		finally:
			controller.detach()

		if cancelEvent.is_set() or controller.isCancelled:
			return SubtitleInspectionResult(success=False, cancelled=True, message="Subtitle check cancelled.")

		if proc.returncode != 0 or not stdoutData.strip():
			return SubtitleInspectionResult(
				success=False,
				message=downloader.classifyErrorMessage(stderrData, stdoutData, proc.returncode),
			)

		try:
			info = json.loads(stdoutData.strip().splitlines()[-1])
		except (ValueError, IndexError):
			log.error("MediaForge: failed to parse subtitle metadata JSON", exc_info=True)
			return SubtitleInspectionResult(success=False, message="Could not read media information.")

		title = str(info.get("title") or "Title unavailable").strip()
		uploader = str(info.get("uploader") or info.get("channel") or "Unknown channel").strip()

		langs: List[str] = []
		for key in ("subtitles", "automatic_captions"):
			mapping = info.get(key)
			if isinstance(mapping, dict):
				for langCode in mapping.keys():
					cleanCode = str(langCode or "").strip()
					if cleanCode and cleanCode not in langs:
						langs.append(cleanCode)

		if langs:
			msg = f"Found {len(langs)} subtitle tracks for {title}."
		else:
			msg = f"No subtitle tracks listed in metadata for {title}; you can still try downloading."

		return SubtitleInspectionResult(
			success=True,
			message=msg,
			title=title,
			uploader=uploader,
			languages=langs,
		)

	def downloadSubtitles(
		self,
		url: str,
		languageCode: str,
		includeAutoSubs: bool,
		outputFormat: str,
		outputDir: str,
		cancelEvent: threading.Event,
		controller: SubprocessController,
		onProgress: Optional[Callable[[float, str], None]] = None,
	) -> SubtitleDownloadResult:
		"""Download subtitles/captions as SRT, VTT, or plain-text Transcript (TXT)."""
		isValid, normalizedOrErr = validateMediaUrl(url)
		if not isValid:
			return SubtitleDownloadResult(success=False, message=normalizedOrErr)

		cleanOutDir = (outputDir or "").strip() or getDefaultSubtitlesOutputDir()
		try:
			os.makedirs(cleanOutDir, exist_ok=True)
		except OSError:
			log.error("MediaForge: failed to create subtitles output folder", exc_info=True)
			return SubtitleDownloadResult(success=False, message="Cannot create or access the output folder.")

		spaceOk, spaceMsg = hasEnoughDiskSpace(cleanOutDir)
		if not spaceOk:
			return SubtitleDownloadResult(success=False, message=spaceMsg)

		if cancelEvent.is_set() or controller.isCancelled:
			return SubtitleDownloadResult(success=False, cancelled=True, message="Download cancelled.")

		ytDlpExe = downloader.resolveExecutable("yt-dlp", config_manager.getToolPath("ytDlpPath"))
		if not ytDlpExe:
			return SubtitleDownloadResult(
				success=False,
				message="yt-dlp was not found. Configure its path or install yt-dlp on the system.",
			)

		fmtKey = (outputFormat or "srt").strip().lower()
		wantTranscriptOnly = fmtKey == "txt"
		ytSubFormat = "srt" if fmtKey in ("srt", "txt") else "vtt"

		cleanLang = (languageCode or "en").strip()
		if not cleanLang or cleanLang.lower() in ("auto", "all"):
			langArg = "all"
		else:
			langArg = cleanLang

		outputTemplate = os.path.join(cleanOutDir, "%(title).95B [%(id)s].%(ext)s")
		existingFiles = set(os.listdir(cleanOutDir))

		cmd = [
			ytDlpExe,
			"--no-warnings",
			"--no-playlist",
			"--skip-download",
			"--write-subs",
			"--sub-langs",
			langArg,
			"--sub-format",
			ytSubFormat,
			"-o",
			outputTemplate,
		]
		if includeAutoSubs:
			cmd.append("--write-auto-subs")

		cmd.append(normalizedOrErr)

		if onProgress is not None:
			onProgress(25.0, "Fetching subtitles from source...")

		try:
			proc = subprocess.Popen(
				cmd,
				stdout=subprocess.PIPE,
				stderr=subprocess.STDOUT,
				stdin=subprocess.DEVNULL,
				text=True,
				encoding="utf-8",
				errors="replace",
				startupinfo=buildHiddenStartupInfo(),
			)
		except OSError:
			log.error("MediaForge: failed to start yt-dlp for subtitles", exc_info=True)
			return SubtitleDownloadResult(success=False, message="Unable to start subtitle download.")

		controller.attach(proc)
		collectedLines: List[str] = []
		try:
			if proc.stdout is not None:
				for rawLine in proc.stdout:
					if cancelEvent.is_set() or controller.isCancelled:
						controller.cancel()
						break
					line = rawLine.strip()
					if line:
						collectedLines.append(line)
						if len(collectedLines) > 80:
							collectedLines.pop(0)
			proc.wait(timeout=60)
		except subprocess.TimeoutExpired:
			controller.cancel()
			return SubtitleDownloadResult(success=False, message="Subtitle download timed out.")
		except Exception:
			log.error("MediaForge: error during subtitle download", exc_info=True)
			controller.cancel()
			return SubtitleDownloadResult(success=False, message="An error occurred while downloading subtitles.")
		finally:
			controller.detach()

		if cancelEvent.is_set() or controller.isCancelled:
			return SubtitleDownloadResult(success=False, cancelled=True, message="Subtitle download cancelled.")

		newFiles: List[str] = []
		for fname in os.listdir(cleanOutDir):
			if fname in existingFiles:
				continue
			fullPath = os.path.join(cleanOutDir, fname)
			if not os.path.isfile(fullPath):
				continue
			ext = os.path.splitext(fname)[1].lower()
			if ext in (".srt", ".vtt", ".ass", ".lrc"):
				newFiles.append(fullPath)

		if not newFiles:
			# Fallback scan for any caption file written within the directory
			for pattern in ("*.srt", "*.vtt"):
				for candidate in glob.glob(os.path.join(cleanOutDir, pattern)):
					if candidate not in newFiles and os.path.getmtime(candidate) >= (proc.args and 0):
						pass

		if not newFiles:
			combinedErr = "\n".join(collectedLines)
			friendly = downloader.classifyErrorMessage(combinedErr, "", proc.returncode)
			if friendly != "An error occurred while processing the media request." and proc.returncode != 0:
				return SubtitleDownloadResult(success=False, message=friendly)
			return SubtitleDownloadResult(
				success=False,
				message="No subtitles or captions were available for the selected language.",
			)

		if onProgress is not None:
			onProgress(75.0, "Finalizing subtitle output...")

		finalFiles: List[str] = []
		if wantTranscriptOnly:
			for capPath in newFiles:
				baseNoExt = os.path.splitext(capPath)[0]
				txtPath = f"{baseNoExt}_transcript.txt"
				if convertCaptionToPlainText(capPath, txtPath):
					finalFiles.append(txtPath)
					try:
						os.remove(capPath)
					except OSError:
						pass
				else:
					finalFiles.append(capPath)
		else:
			finalFiles.extend(newFiles)

		if onProgress is not None:
			onProgress(100.0, "Done.")

		firstFile = finalFiles[0]
		return SubtitleDownloadResult(
			success=True,
			message=f"Saved {len(finalFiles)} file(s) to {cleanOutDir}.",
			outputPath=cleanOutDir,
			savedFiles=finalFiles,
		)