# -*- coding: UTF-8 -*-

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from typing import Callable, Optional
import wx
from logHandler import log

try:
	import winsound
except ImportError:
	winsound = None

from . import config_manager
from . import downloader
from . import media_tools
from . import notifier
from . import process_manager


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def _formatSecondsReadable(seconds: float) -> str:
	total = max(0, int(seconds))
	hours = total // 3600
	minutes = (total % 3600) // 60
	secs = total % 60
	if hours > 0:
		return f"{hours:02d}:{minutes:02d}:{secs:02d}"
	return f"{minutes:02d}:{secs:02d}"


def _probeMediaDurationSeconds(sourcePath: str, ffmpegExe: Optional[str]) -> Optional[float]:
	"""Detect total duration in seconds using ffprobe or ffmpeg stderr."""
	if not sourcePath or not os.path.isfile(sourcePath):
		return None

	ffprobeExe = None
	if ffmpegExe:
		candidate = os.path.join(
			os.path.dirname(ffmpegExe),
			"ffprobe.exe" if os.name == "nt" else "ffprobe",
		)
		if os.path.isfile(candidate):
			ffprobeExe = candidate
	if not ffprobeExe:
		ffprobeExe = shutil.which("ffprobe") or shutil.which("ffprobe.exe" if os.name == "nt" else "ffprobe")

	if ffprobeExe:
		try:
			proc = subprocess.run(
				[
					ffprobeExe,
					"-v",
					"quiet",
					"-print_format",
					"json",
					"-show_format",
					sourcePath,
				],
				stdin=subprocess.DEVNULL,
				stdout=subprocess.PIPE,
				stderr=subprocess.PIPE,
				text=True,
				encoding="utf-8",
				errors="replace",
				timeout=10,
				startupinfo=process_manager.buildHiddenStartupInfo(),
			)
			if proc.returncode == 0 and proc.stdout:
				data = json.loads(proc.stdout)
				durStr = (data.get("format") or {}).get("duration")
				if durStr is not None:
					val = float(durStr)
					if val > 0:
						return val
		except Exception:
			pass

	if ffmpegExe:
		try:
			proc = subprocess.run(
				[ffmpegExe, "-hide_banner", "-i", sourcePath],
				stdin=subprocess.DEVNULL,
				stdout=subprocess.PIPE,
				stderr=subprocess.PIPE,
				text=True,
				encoding="utf-8",
				errors="replace",
				timeout=10,
				startupinfo=process_manager.buildHiddenStartupInfo(),
			)
			match = _DURATION_RE.search(proc.stderr or "")
			if match:
				hours = int(match.group(1))
				minutes = int(match.group(2))
				secs = float(match.group(3))
				total = hours * 3600 + minutes * 60 + secs
				if total > 0:
					return total
		except Exception:
			pass

	return None


class MediaToolsDialog(wx.Dialog):
	"""Audio & video utilities dialog with full selection preview, total duration readout, sliders & inputs, and output folder button."""

	_OPERATIONS = [
		("Extract Audio (MP3 / WAV)", "extract_audio"),
		("Trim Duration", "trim"),
		("Normalize Volume", "normalize"),
		("Change Audio Bitrate (MP3)", "bitrate"),
	]
	_BITRATES = ["320k", "192k", "128k"]
	_EXTRACT_FORMATS = ["mp3", "wav"]

	def __init__(
		self,
		parent: Optional[wx.Window],
		statusNotifier: Optional[notifier.StatusNotifier] = None,
		onCloseCallback: Optional[Callable[[], None]] = None,
	):
		super().__init__(
			parent,
			title="Audio & Video Utilities",
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
		)
		self._notifier = statusNotifier or notifier.StatusNotifier()
		self._onCloseCallback = onCloseCallback
		self._processor = media_tools.MediaProcessor()
		self._runner = process_manager.BackgroundTaskRunner()
		self._isBusy = False
		self._isClosing = False
		self._isPreviewPlaying = False
		self._syncingTime = False
		self._lastOutputDir: str = ""
		self._previewTempPath: Optional[str] = None
		self._ffplayProc: Optional[subprocess.Popen] = None
		self._previewStopTimer = wx.Timer(self)
		self._mediaDurationSec: Optional[float] = None

		self._buildControls()
		self._layoutControls()
		self._bindEvents()
		self._loadInitialValues()
		self._syncControlStates()

		self.SetMinSize((580, 590))
		self.Fit()
		self.CentreOnParent()
		wx.CallAfter(self._inputText.SetFocus)

	def _buildControls(self) -> None:
		panel = self

		self._inputLabel = wx.StaticText(panel, label="&Source Media File:")
		self._inputText = wx.TextCtrl(panel, name="Source Media File")
		self._browseInputBtn = wx.Button(panel, label="B&rowse...")

		self._durationLabel = wx.StaticText(panel, label="Total &Duration:")
		self._durationText = wx.TextCtrl(
			panel,
			value="Unknown",
			name="Total Duration",
			style=wx.TE_READONLY,
		)

		self._playBtn = wx.Button(panel, label="&Play / Pause")
		self._stopBtn = wx.Button(panel, label="St&op Preview")
		self._previewSelectionBtn = wx.Button(panel, label="Preview &Selection")

		self._opLabel = wx.StaticText(panel, label="&Utility Type:")
		self._opChoice = wx.Choice(
			panel,
			choices=[label for label, _ in self._OPERATIONS],
			name="Utility Type",
		)
		self._opChoice.SetSelection(0)

		self._extFmtLabel = wx.StaticText(panel, label="Extract &Format:")
		self._extFmtChoice = wx.Choice(
			panel,
			choices=self._EXTRACT_FORMATS,
			name="Extract Format",
		)
		self._extFmtChoice.SetSelection(0)

		self._bitrateLabel = wx.StaticText(panel, label="Audio &Bitrate:")
		self._bitrateChoice = wx.Choice(
			panel,
			choices=self._BITRATES,
			name="Audio Bitrate",
		)
		self._bitrateChoice.SetSelection(1)

		self._startLabel = wx.StaticText(panel, label="Star&t Time (MM:SS / HH:MM:SS):")
		self._startText = wx.TextCtrl(panel, value="00:00", name="Start Time")
		self._startSlider = wx.Slider(
			panel,
			value=0,
			minValue=0,
			maxValue=600,
			name="Start Time Slider (seconds)",
			style=wx.SL_HORIZONTAL,
		)

		self._endLabel = wx.StaticText(panel, label="&End Time (MM:SS / HH:MM:SS):")
		self._endText = wx.TextCtrl(panel, value="01:00", name="End Time")
		self._endSlider = wx.Slider(
			panel,
			value=60,
			minValue=0,
			maxValue=600,
			name="End Time Slider (seconds)",
			style=wx.SL_HORIZONTAL,
		)

		self._outDirLabel = wx.StaticText(panel, label="Output Fo&lder:")
		self._outDirText = wx.TextCtrl(panel, name="Output Folder")
		self._browseOutBtn = wx.Button(panel, label="Choose &Folder...")

		self._runBtn = wx.Button(panel, label="R&un Process")
		self._cancelBtn = wx.Button(panel, label="&Cancel")
		self._openFolderBtn = wx.Button(panel, label="Ope&n Output Folder")

		self._statusLabel = wx.StaticText(panel, label="P&rocess Status:")
		self._statusText = wx.TextCtrl(
			panel,
			value="Select a source media file, check total duration, adjust start/end points when trimming, then preview or run.",
			name="Process Status",
			style=wx.TE_READONLY | wx.TE_MULTILINE,
		)

		self._closeBtn = wx.Button(panel, id=wx.ID_CANCEL, label="Cl&ose")

	def _layoutControls(self) -> None:
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		pad = 8

		mainSizer.Add(self._inputLabel, flag=wx.LEFT | wx.RIGHT | wx.TOP, border=pad)
		inRow = wx.BoxSizer(wx.HORIZONTAL)
		inRow.Add(self._inputText, proportion=1, flag=wx.EXPAND | wx.RIGHT, border=pad)
		inRow.Add(self._browseInputBtn, proportion=0)
		mainSizer.Add(inRow, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		durRow = wx.BoxSizer(wx.HORIZONTAL)
		durRow.Add(self._durationLabel, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=pad)
		durRow.Add(self._durationText, proportion=1, flag=wx.EXPAND)
		mainSizer.Add(durRow, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		playRow = wx.BoxSizer(wx.HORIZONTAL)
		playRow.Add(self._playBtn, flag=wx.RIGHT, border=pad)
		playRow.Add(self._stopBtn, flag=wx.RIGHT, border=pad)
		playRow.Add(self._previewSelectionBtn)
		mainSizer.Add(playRow, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		grid = wx.FlexGridSizer(rows=5, cols=2, vgap=6, hgap=10)
		grid.AddGrowableCol(1, proportion=1)

		grid.Add(self._opLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		grid.Add(self._opChoice, flag=wx.EXPAND)

		grid.Add(self._extFmtLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		grid.Add(self._extFmtChoice, flag=wx.EXPAND)

		grid.Add(self._bitrateLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		grid.Add(self._bitrateChoice, flag=wx.EXPAND)

		grid.Add(self._startLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		startBox = wx.BoxSizer(wx.HORIZONTAL)
		startBox.Add(self._startText, proportion=0, flag=wx.RIGHT, border=pad)
		startBox.Add(self._startSlider, proportion=1, flag=wx.EXPAND)
		grid.Add(startBox, flag=wx.EXPAND)

		grid.Add(self._endLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		endBox = wx.BoxSizer(wx.HORIZONTAL)
		endBox.Add(self._endText, proportion=0, flag=wx.RIGHT, border=pad)
		endBox.Add(self._endSlider, proportion=1, flag=wx.EXPAND)
		grid.Add(endBox, flag=wx.EXPAND)

		mainSizer.Add(grid, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		mainSizer.Add(self._outDirLabel, flag=wx.LEFT | wx.RIGHT, border=pad)
		outRow = wx.BoxSizer(wx.HORIZONTAL)
		outRow.Add(self._outDirText, proportion=1, flag=wx.EXPAND | wx.RIGHT, border=pad)
		outRow.Add(self._browseOutBtn, proportion=0)
		mainSizer.Add(outRow, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		actRow = wx.BoxSizer(wx.HORIZONTAL)
		actRow.Add(self._runBtn, flag=wx.RIGHT, border=pad)
		actRow.Add(self._cancelBtn, flag=wx.RIGHT, border=pad)
		actRow.Add(self._openFolderBtn)
		mainSizer.Add(actRow, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		mainSizer.Add(self._statusLabel, flag=wx.LEFT | wx.RIGHT, border=pad)
		mainSizer.Add(
			self._statusText,
			proportion=1,
			flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM,
			border=pad,
		)

		botRow = wx.BoxSizer(wx.HORIZONTAL)
		botRow.AddStretchSpacer()
		botRow.Add(self._closeBtn, flag=wx.ALL, border=pad)
		mainSizer.Add(botRow, flag=wx.EXPAND)

		self.SetSizer(mainSizer)

	def _bindEvents(self) -> None:
		self._browseInputBtn.Bind(wx.EVT_BUTTON, self._onBrowseInput)
		self._inputText.Bind(wx.EVT_TEXT, self._onInputTextTyped)
		self._inputText.Bind(wx.EVT_KILL_FOCUS, self._onInputPathBlur)

		self._playBtn.Bind(wx.EVT_BUTTON, self._onPlayPause)
		self._stopBtn.Bind(wx.EVT_BUTTON, self._onStopPreview)
		self._previewSelectionBtn.Bind(wx.EVT_BUTTON, self._onPreviewSelection)
		self.Bind(wx.EVT_TIMER, self._onPreviewAutoStop, self._previewStopTimer)

		self._opChoice.Bind(wx.EVT_CHOICE, self._onOperationChanged)

		self._startText.Bind(wx.EVT_TEXT, self._onStartTextChanged)
		self._endText.Bind(wx.EVT_TEXT, self._onEndTextChanged)
		self._startSlider.Bind(wx.EVT_SLIDER, self._onStartSliderChanged)
		self._endSlider.Bind(wx.EVT_SLIDER, self._onEndSliderChanged)

		self._browseOutBtn.Bind(wx.EVT_BUTTON, self._onBrowseOutput)
		self._runBtn.Bind(wx.EVT_BUTTON, self._onRun)
		self._cancelBtn.Bind(wx.EVT_BUTTON, self._onCancel)
		self._openFolderBtn.Bind(wx.EVT_BUTTON, self._onOpenResultFolder)
		self._closeBtn.Bind(wx.EVT_BUTTON, self._onCloseButton)
		self.Bind(wx.EVT_CLOSE, self._onWindowClose)

	def _loadInitialValues(self) -> None:
		try:
			outDir = media_tools.getDefaultToolsOutputDir()
			self._outDirText.SetValue(outDir)
			self._lastOutputDir = outDir
		except OSError:
			self._outDirText.SetValue("")

	def _getSelectedOperation(self) -> str:
		idx = self._opChoice.GetSelection()
		if 0 <= idx < len(self._OPERATIONS):
			return self._OPERATIONS[idx][1]
		return "extract_audio"

	def _setStatus(self, text: str, speak: bool = False, isError: bool = False) -> None:
		if self._isClosing or not self:
			return
		try:
			self._statusText.SetValue(text)
			if speak:
				if isError:
					self._notifier.announceError(text)
				else:
					self._notifier.announce(text)
		except Exception:
			log.debugWarning("MediaForge: failed to update media tools status", exc_info=True)

	def _syncControlStates(self) -> None:
		idle = not self._isBusy
		op = self._getSelectedOperation()
		hasFile = bool(self._inputText.GetValue().strip().strip('"'))

		self._inputText.Enable(idle)
		self._browseInputBtn.Enable(idle)

		canPlay = idle and hasFile
		self._playBtn.Enable(canPlay)
		self._stopBtn.Enable(canPlay)
		self._previewSelectionBtn.Enable(canPlay)

		self._opChoice.Enable(idle)

		isExtract = op == "extract_audio"
		isTrim = op == "trim"
		usesBitrate = op in ("extract_audio", "bitrate", "normalize")

		self._extFmtChoice.Enable(idle and isExtract)
		self._bitrateChoice.Enable(idle and usesBitrate)

		self._startText.Enable(idle and isTrim)
		self._endText.Enable(idle and isTrim)
		self._startSlider.Enable(idle and isTrim)
		self._endSlider.Enable(idle and isTrim)

		self._outDirText.Enable(idle)
		self._browseOutBtn.Enable(idle)
		self._runBtn.Enable(idle)
		self._cancelBtn.Enable(self._isBusy)
		self._openFolderBtn.Enable(idle)
		self._closeBtn.Enable(idle)

	def _updateMediaDurationReadout(self, filePath: str) -> None:
		cleanPath = (filePath or "").strip().strip('"')
		if not cleanPath or not os.path.isfile(cleanPath):
			self._mediaDurationSec = None
			self._durationText.SetValue("Unknown")
			return

		self._durationText.SetValue("Detecting...")

		def _worker():
			ffmpegExe = downloader.resolveExecutable("ffmpeg", config_manager.getToolPath("ffmpegPath"))
			durSec = _probeMediaDurationSeconds(cleanPath, ffmpegExe)
			if self._isClosing:
				return
			wx.CallAfter(self._applyProbedDuration, cleanPath, durSec)

		threading.Thread(target=_worker, name="MediaForgeProbeDuration", daemon=True).start()

	def _applyProbedDuration(self, filePath: str, durSec: Optional[float]) -> None:
		if self._isClosing or not self:
			return
		currentTyped = self._inputText.GetValue().strip().strip('"')
		if os.path.normpath(currentTyped).lower() != os.path.normpath(filePath).lower():
			return

		self._mediaDurationSec = durSec
		if durSec is None or durSec <= 0:
			self._durationText.SetValue("Unknown")
			return

		readable = _formatSecondsReadable(durSec)
		self._durationText.SetValue(readable)

		maxSec = max(1, int(durSec))
		self._syncingTime = True
		try:
			self._startSlider.SetRange(0, maxSec)
			self._endSlider.SetRange(0, maxSec)
			currentEnd = media_tools.parseTimeToSeconds(self._endText.GetValue())
			if currentEnd is None or currentEnd > maxSec:
				defaultEnd = min(maxSec, max(1, int(durSec)))
				self._endSlider.SetValue(defaultEnd)
				self._endText.SetValue(_formatSecondsReadable(float(defaultEnd)))
		finally:
			self._syncingTime = False

	def _findFfplay(self) -> Optional[str]:
		ffmpegPath = downloader.resolveExecutable("ffmpeg", config_manager.getToolPath("ffmpegPath"))
		if ffmpegPath:
			candidate = os.path.join(os.path.dirname(ffmpegPath), "ffplay.exe" if os.name == "nt" else "ffplay")
			if os.path.isfile(candidate):
				return candidate
		return shutil.which("ffplay") or shutil.which("ffplay.exe" if os.name == "nt" else "ffplay")

	def _cleanupPreviewTemp(self) -> None:
		tempPath = self._previewTempPath
		self._previewTempPath = None
		if tempPath and os.path.isfile(tempPath):
			try:
				os.remove(tempPath)
			except OSError:
				pass

	def _stopPreviewPlayback(self, announce: bool = False) -> None:
		self._previewStopTimer.Stop()
		self._isPreviewPlaying = False
		if winsound is not None and os.name == "nt":
			try:
				winsound.PlaySound(None, winsound.SND_PURGE)
			except Exception:
				pass
		proc = self._ffplayProc
		self._ffplayProc = None
		if proc is not None and proc.poll() is None:
			try:
				proc.terminate()
				proc.wait(timeout=1.0)
			except Exception:
				try:
					proc.kill()
				except Exception:
					pass
		self._cleanupPreviewTemp()
		if announce:
			self._setStatus("Preview stopped.", speak=True)

	def _onPreviewAutoStop(self, evt) -> None:
		self._stopPreviewPlayback(announce=False)
		self._setStatus("Preview finished.", speak=True)

	def _playSegmentWithFfmpeg(self, sourcePath: str, startSec: float, durationSec: float, statusMsg: str) -> None:
		ffmpegExe = downloader.resolveExecutable("ffmpeg", config_manager.getToolPath("ffmpegPath"))
		if not ffmpegExe:
			self._setStatus(
				"FFmpeg is required to play preview segments.",
				speak=True,
				isError=True,
			)
			return

		self._stopPreviewPlayback(announce=False)
		self._setStatus(f"Preparing preview from {_formatSecondsReadable(startSec)}...", speak=True)

		def _worker():
			fd, wavPath = tempfile.mkstemp(prefix="mf_preview_", suffix=".wav")
			os.close(fd)
			cmd = [
				ffmpegExe,
				"-y",
				"-hide_banner",
				"-loglevel",
				"error",
				"-ss",
				f"{max(0.0, startSec):.2f}",
				"-t",
				f"{max(0.5, durationSec):.2f}",
				"-i",
				sourcePath,
				"-vn",
				"-ac",
				"1",
				"-ar",
				"22050",
				"-f",
				"wav",
				wavPath,
			]
			renderTimeout = max(30.0, min(600.0, durationSec * 2.0 + 15.0))
			try:
				proc = subprocess.run(
					cmd,
					stdin=subprocess.DEVNULL,
					stdout=subprocess.PIPE,
					stderr=subprocess.PIPE,
					timeout=renderTimeout,
					startupinfo=process_manager.buildHiddenStartupInfo(),
				)
				if self._isClosing:
					try:
						os.remove(wavPath)
					except OSError:
						pass
					return
				if proc.returncode != 0 or not os.path.isfile(wavPath) or os.path.getsize(wavPath) == 0:
					try:
						os.remove(wavPath)
					except OSError:
						pass
					wx.CallAfter(
						self._setStatus,
						"Unable to generate preview clip for this selection.",
						True,
						True,
					)
					return
				wx.CallAfter(self._startWavPlayback, wavPath, durationSec, statusMsg)
			except Exception:
				try:
					os.remove(wavPath)
				except OSError:
					pass
				log.debugWarning("MediaForge: preview segment failed", exc_info=True)
				wx.CallAfter(self._setStatus, "Preview failed.", True, True)

		threading.Thread(target=_worker, name="MediaForgePreview", daemon=True).start()

	def _startWavPlayback(self, wavPath: str, durationSec: float, statusMsg: str) -> None:
		if self._isClosing or not self:
			try:
				os.remove(wavPath)
			except OSError:
				pass
			return

		self._stopPreviewPlayback(announce=False)
		self._previewTempPath = wavPath
		self._isPreviewPlaying = True

		played = False
		if winsound is not None and os.name == "nt":
			try:
				winsound.PlaySound(wavPath, winsound.SND_FILENAME | winsound.SND_ASYNC)
				played = True
			except Exception:
				played = False

		if not played:
			ffplayExe = self._findFfplay()
			if ffplayExe:
				try:
					self._ffplayProc = subprocess.Popen(
						[ffplayExe, "-nodisp", "-autoexit", "-loglevel", "quiet", wavPath],
						stdin=subprocess.DEVNULL,
						stdout=subprocess.DEVNULL,
						stderr=subprocess.DEVNULL,
						startupinfo=process_manager.buildHiddenStartupInfo(),
					)
					played = True
				except Exception:
					played = False

		if not played:
			self._cleanupPreviewTemp()
			self._isPreviewPlaying = False
			self._setStatus("Unable to play preview audio on this device.", speak=True, isError=True)
			return

		stopMs = max(600, int((durationSec + 0.35) * 1000))
		self._previewStopTimer.Start(stopMs, oneShot=True)
		self._setStatus(statusMsg, speak=True)

	def _onPlayPause(self, evt) -> None:
		path = self._inputText.GetValue().strip().strip('"')
		if not path or not os.path.isfile(path):
			self._setStatus("Select a valid source media file first.", speak=True, isError=True)
			return

		if self._isPreviewPlaying:
			self._stopPreviewPlayback(announce=True)
			return

		startSec = media_tools.parseTimeToSeconds(self._startText.GetValue())
		posSec = startSec if startSec is not None else 0.0
		fullDur = (self._mediaDurationSec - posSec) if (self._mediaDurationSec and self._mediaDurationSec > posSec) else 10.0
		self._playSegmentWithFfmpeg(
			path,
			startSec=posSec,
			durationSec=fullDur,
			statusMsg=f"Playing from {_formatSecondsReadable(posSec)}.",
		)

	def _onStopPreview(self, evt) -> None:
		self._stopPreviewPlayback(announce=True)

	def _onPreviewSelection(self, evt) -> None:
		path = self._inputText.GetValue().strip().strip('"')
		if not path or not os.path.isfile(path):
			self._setStatus("Select a valid source media file first.", speak=True, isError=True)
			return

		startSec = media_tools.parseTimeToSeconds(self._startText.GetValue())
		endSec = media_tools.parseTimeToSeconds(self._endText.GetValue())
		if startSec is None or endSec is None:
			self._setStatus("Start time or end time is not valid.", speak=True, isError=True)
			return
		if endSec <= startSec:
			self._setStatus("End time must be greater than start time.", speak=True, isError=True)
			return

		selDuration = endSec - startSec
		self._playSegmentWithFfmpeg(
			path,
			startSec=startSec,
			durationSec=selDuration,
			statusMsg=f"Previewing selection from {_formatSecondsReadable(startSec)} to {_formatSecondsReadable(endSec)} ({_formatSecondsReadable(selDuration)}).",
		)

	def _onStartSliderChanged(self, evt) -> None:
		if self._syncingTime:
			return
		self._syncingTime = True
		try:
			sec = float(self._startSlider.GetValue())
			self._startText.SetValue(_formatSecondsReadable(sec))
		finally:
			self._syncingTime = False

	def _onEndSliderChanged(self, evt) -> None:
		if self._syncingTime:
			return
		self._syncingTime = True
		try:
			sec = float(self._endSlider.GetValue())
			self._endText.SetValue(_formatSecondsReadable(sec))
		finally:
			self._syncingTime = False

	def _onStartTextChanged(self, evt) -> None:
		if self._syncingTime:
			return
		sec = media_tools.parseTimeToSeconds(self._startText.GetValue())
		if sec is not None:
			self._syncingTime = True
			try:
				clamped = max(0, min(self._startSlider.GetMax(), int(sec)))
				self._startSlider.SetValue(clamped)
			finally:
				self._syncingTime = False

	def _onEndTextChanged(self, evt) -> None:
		if self._syncingTime:
			return
		sec = media_tools.parseTimeToSeconds(self._endText.GetValue())
		if sec is not None:
			self._syncingTime = True
			try:
				clamped = max(0, min(self._endSlider.GetMax(), int(sec)))
				self._endSlider.SetValue(clamped)
			finally:
				self._syncingTime = False

	def _onInputTextTyped(self, evt) -> None:
		self._syncControlStates()
		evt.Skip()

	def _onInputPathBlur(self, evt) -> None:
		self._syncControlStates()
		self._updateMediaDurationReadout(self._inputText.GetValue())
		evt.Skip()

	def _onOperationChanged(self, evt) -> None:
		self._syncControlStates()

	def _onBrowseInput(self, evt) -> None:
		dlg = wx.FileDialog(
			self,
			message="Select an audio or video file",
			wildcard="Media Files (*.*)|*.*",
			style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
		)
		try:
			if dlg.ShowModal() == wx.ID_OK:
				selectedFile = dlg.GetPath()
				self._inputText.SetValue(selectedFile)
				self._syncControlStates()
				self._updateMediaDurationReadout(selectedFile)
				self._setStatus(f"Selected file: {os.path.basename(selectedFile)}.", speak=True)
		finally:
			dlg.Destroy()

	def _onBrowseOutput(self, evt) -> None:
		currentDir = self._outDirText.GetValue().strip() or media_tools.getDefaultToolsOutputDir()
		dlg = wx.DirDialog(
			self,
			message="Select utility output folder",
			defaultPath=currentDir if os.path.isdir(currentDir) else "",
			style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST,
		)
		try:
			if dlg.ShowModal() == wx.ID_OK:
				selectedPath = dlg.GetPath()
				self._outDirText.SetValue(selectedPath)
				self._lastOutputDir = selectedPath
		finally:
			dlg.Destroy()

	def _onOpenResultFolder(self, evt) -> None:
		typedDir = self._outDirText.GetValue().strip()
		try:
			if self._lastOutputDir and os.path.isdir(self._lastOutputDir):
				targetDir = self._lastOutputDir
			elif typedDir:
				os.makedirs(typedDir, exist_ok=True)
				targetDir = typedDir
			else:
				targetDir = media_tools.getDefaultToolsOutputDir()

			if os.name == "nt":
				os.startfile(targetDir)
			else:
				subprocess.Popen(["xdg-open", targetDir])
			self._notifier.announce(f"Opening folder {targetDir}.")
		except Exception:
			log.error("MediaForge: failed to open utility output folder", exc_info=True)
			self._setStatus("Unable to open the output folder.", speak=True, isError=True)

	def _onRun(self, evt) -> None:
		if self._isBusy:
			return

		self._stopPreviewPlayback(announce=False)

		inputPath = self._inputText.GetValue().strip()
		op = self._getSelectedOperation()
		extFmt = self._extFmtChoice.GetStringSelection() or "mp3"
		bitrate = self._bitrateChoice.GetStringSelection() or "192k"
		startTime = self._startText.GetValue().strip()
		endTime = self._endText.GetValue().strip()
		outDir = self._outDirText.GetValue().strip() or media_tools.getDefaultToolsOutputDir()

		self._isBusy = True
		self._syncControlStates()
		self._setStatus("Running media utility...", speak=True)

		def _onProgress(pct: float, detail: str) -> None:
			if self._isClosing:
				return
			wx.CallAfter(self._setStatus, f"Progress: {int(pct)}% — {detail}", False, False)

		def _worker(cancelEvent, controller):
			result = self._processor.processMedia(
				inputPath=inputPath,
				operation=op,
				outputDir=outDir,
				cancelEvent=cancelEvent,
				controller=controller,
				onProgress=_onProgress,
				extractFormat=extFmt,
				startTimeText=startTime,
				endTimeText=endTime,
				bitrate=bitrate,
			)
			wx.CallAfter(self._onFinished, result)

		if not self._runner.startTask(_worker, name="MediaForgeMediaTools"):
			self._isBusy = False
			self._syncControlStates()
			self._setStatus("Another process is already running.", speak=True, isError=True)

	def _onFinished(self, result: media_tools.MediaToolResult) -> None:
		if self._isClosing or not self:
			return
		self._isBusy = False
		self._syncControlStates()

		if result.success:
			if result.outputPath:
				self._lastOutputDir = os.path.dirname(result.outputPath) or self._lastOutputDir
			self._setStatus(result.message, speak=True)
		elif result.cancelled:
			self._setStatus(result.message or "Process cancelled.", speak=True)
		else:
			self._setStatus(result.message, speak=True, isError=True)

	def _onCancel(self, evt) -> None:
		if not self._isBusy:
			return
		self._setStatus("Cancelling process...", speak=True)
		self._runner.cancelCurrent()

	def _onCloseButton(self, evt) -> None:
		if self._isBusy:
			self._setStatus("Cancel the running process before closing the dialog.", speak=True, isError=True)
			return
		self.Close()

	def _onWindowClose(self, evt) -> None:
		if self._isBusy:
			if evt.CanVeto():
				evt.Veto()
			self._setStatus("A process is currently running. Cancel it first.", speak=True, isError=True)
			return

		self._isClosing = True
		self._stopPreviewPlayback(announce=False)
		self._runner.cleanup()
		if callable(self._onCloseCallback):
			try:
				self._onCloseCallback()
			except Exception:
				log.debugWarning("MediaForge: error in media tools onCloseCallback", exc_info=True)
		self.Destroy()

	def requestCleanup(self) -> None:
		self._isClosing = True
		self._stopPreviewPlayback(announce=False)
		self._runner.cleanup()