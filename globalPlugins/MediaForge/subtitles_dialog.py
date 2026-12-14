# -*- coding: UTF-8 -*-

import os
import subprocess
from typing import Callable, List, Optional
import wx
from logHandler import log

from . import downloader
from . import notifier
from . import process_manager
from . import subtitles


class SubtitlesDialog(wx.Dialog):
	"""Dialog for inspecting and downloading subtitles or plain-text transcripts."""

	_FORMAT_CHOICES = [
		("SRT Subtitle (.srt)", "srt"),
		("WebVTT Subtitle (.vtt)", "vtt"),
		("Plain Text Transcript (.txt)", "txt"),
	]
	_DEFAULT_LANGUAGES = ["en", "id", "auto"]

	def __init__(
		self,
		parent: Optional[wx.Window],
		statusNotifier: Optional[notifier.StatusNotifier] = None,
		onCloseCallback: Optional[Callable[[], None]] = None,
	):
		super().__init__(
			parent,
			title="Download Subtitles / Transcript",
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
		)
		self._notifier = statusNotifier or notifier.StatusNotifier()
		self._onCloseCallback = onCloseCallback
		self._subDownloader = subtitles.SubtitleDownloader()
		self._runner = process_manager.BackgroundTaskRunner()
		self._isBusy = False
		self._isClosing = False
		self._lastOutputDir: str = ""

		self._buildControls()
		self._layoutControls()
		self._bindEvents()
		self._loadInitialValues()
		self._syncControlStates()

		self.SetMinSize((540, 470))
		self.Fit()
		self.CentreOnParent()
		wx.CallAfter(self._urlText.SetFocus)

	def _buildControls(self) -> None:
		panel = self

		# Unique mnemonics (Alt + letter):
		# Media URL -> Alt+U
		# Inspect Subtitles -> Alt+I
		# Media Title -> Alt+T
		# Language -> Alt+L
		# Include Auto-Generated Captions -> Alt+A
		# Output Format -> Alt+F
		# Output Folder -> Alt+O
		# Choose Folder... -> Alt+R
		# Start Download -> Alt+D
		# Cancel -> Alt+C
		# Open Output Folder -> Alt+N
		# Process Status -> Alt+S
		# Close -> Alt+E

		self._urlLabel = wx.StaticText(panel, label="Media &URL:")
		self._urlText = wx.TextCtrl(
			panel,
			name="Media URL",
			style=wx.TE_PROCESS_ENTER,
		)
		self._inspectBtn = wx.Button(panel, label="&Inspect Subtitles")

		self._titleLabel = wx.StaticText(panel, label="Media &Title:")
		self._titleText = wx.TextCtrl(
			panel,
			value="Not checked",
			name="Media Title",
			style=wx.TE_READONLY,
		)

		self._langLabel = wx.StaticText(panel, label="&Language Code:")
		self._langCombo = wx.ComboBox(
			panel,
			choices=list(self._DEFAULT_LANGUAGES),
			name="Language Code",
			style=wx.CB_DROPDOWN,
		)
		self._langCombo.SetValue("en")

		self._autoSubsCheck = wx.CheckBox(
			panel,
			label="Include &Auto-Generated Captions",
			name="Include Auto-Generated Captions",
		)
		self._autoSubsCheck.SetValue(True)

		self._formatLabel = wx.StaticText(panel, label="Output &Format:")
		self._formatChoice = wx.Choice(
			panel,
			choices=[label for label, _ in self._FORMAT_CHOICES],
			name="Output Format",
		)
		self._formatChoice.SetSelection(0)

		self._folderLabel = wx.StaticText(panel, label="&Output Folder:")
		self._folderText = wx.TextCtrl(panel, name="Output Folder")
		self._browseBtn = wx.Button(panel, label="Choose Folde&r...")

		self._downloadBtn = wx.Button(panel, label="Start &Download")
		self._cancelBtn = wx.Button(panel, label="&Cancel")
		self._openFolderBtn = wx.Button(panel, label="Ope&n Output Folder")

		self._statusLabel = wx.StaticText(panel, label="P&rocess Status:")
		self._statusText = wx.TextCtrl(
			panel,
			value="Enter a media URL, optionally inspect available languages, then start download.",
			name="Process Status",
			style=wx.TE_READONLY | wx.TE_MULTILINE,
		)

		self._closeBtn = wx.Button(panel, id=wx.ID_CANCEL, label="Clos&e")

	def _layoutControls(self) -> None:
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		pad = 8

		mainSizer.Add(self._urlLabel, flag=wx.LEFT | wx.RIGHT | wx.TOP, border=pad)
		urlRow = wx.BoxSizer(wx.HORIZONTAL)
		urlRow.Add(self._urlText, proportion=1, flag=wx.EXPAND | wx.RIGHT, border=pad)
		urlRow.Add(self._inspectBtn, proportion=0)
		mainSizer.Add(urlRow, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		grid = wx.FlexGridSizer(rows=3, cols=2, vgap=6, hgap=10)
		grid.AddGrowableCol(1, proportion=1)

		grid.Add(self._titleLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		grid.Add(self._titleText, flag=wx.EXPAND)

		grid.Add(self._langLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		grid.Add(self._langCombo, flag=wx.EXPAND)

		grid.Add(self._formatLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		grid.Add(self._formatChoice, flag=wx.EXPAND)

		mainSizer.Add(grid, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)
		mainSizer.Add(self._autoSubsCheck, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		mainSizer.Add(self._folderLabel, flag=wx.LEFT | wx.RIGHT, border=pad)
		folderRow = wx.BoxSizer(wx.HORIZONTAL)
		folderRow.Add(self._folderText, proportion=1, flag=wx.EXPAND | wx.RIGHT, border=pad)
		folderRow.Add(self._browseBtn, proportion=0)
		mainSizer.Add(folderRow, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		actRow = wx.BoxSizer(wx.HORIZONTAL)
		actRow.Add(self._downloadBtn, flag=wx.RIGHT, border=pad)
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
		self._urlText.Bind(wx.EVT_TEXT, self._onUrlChanged)
		self._urlText.Bind(wx.EVT_TEXT_ENTER, self._onInspect)
		self._inspectBtn.Bind(wx.EVT_BUTTON, self._onInspect)
		self._browseBtn.Bind(wx.EVT_BUTTON, self._onBrowseFolder)
		self._downloadBtn.Bind(wx.EVT_BUTTON, self._onDownload)
		self._cancelBtn.Bind(wx.EVT_BUTTON, self._onCancel)
		self._openFolderBtn.Bind(wx.EVT_BUTTON, self._onOpenFolder)
		self._closeBtn.Bind(wx.EVT_BUTTON, self._onCloseButton)
		self.Bind(wx.EVT_CLOSE, self._onWindowClose)

	def _loadInitialValues(self) -> None:
		try:
			outDir = subtitles.getDefaultSubtitlesOutputDir()
			self._folderText.SetValue(outDir)
			self._lastOutputDir = outDir
		except OSError:
			self._folderText.SetValue("")

	def _getSelectedFormatCode(self) -> str:
		idx = self._formatChoice.GetSelection()
		if 0 <= idx < len(self._FORMAT_CHOICES):
			return self._FORMAT_CHOICES[idx][1]
		return "srt"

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
			log.debugWarning("MediaForge: failed to update subtitles dialog status", exc_info=True)

	def _syncControlStates(self) -> None:
		idle = not self._isBusy
		self._urlText.Enable(idle)
		self._inspectBtn.Enable(idle)
		self._langCombo.Enable(idle)
		self._autoSubsCheck.Enable(idle)
		self._formatChoice.Enable(idle)
		self._folderText.Enable(idle)
		self._browseBtn.Enable(idle)
		self._downloadBtn.Enable(idle)
		self._cancelBtn.Enable(self._isBusy)
		self._openFolderBtn.Enable(idle)
		self._closeBtn.Enable(idle)

	def _onUrlChanged(self, evt) -> None:
		if not self._isBusy and self._titleText.GetValue() != "Not checked":
			self._titleText.SetValue("Not checked")

	def _updateLanguageChoices(self, langs: List[str]) -> None:
		currentVal = self._langCombo.GetValue().strip()
		merged: List[str] = []
		for item in langs + self._DEFAULT_LANGUAGES:
			if item and item not in merged:
				merged.append(item)
		self._langCombo.Set(merged)
		if currentVal:
			self._langCombo.SetValue(currentVal)
		elif merged:
			self._langCombo.SetValue(merged[0])

	def _onInspect(self, evt) -> None:
		if self._isBusy:
			return
		url = self._urlText.GetValue().strip()
		self._isBusy = True
		self._syncControlStates()
		self._setStatus("Checking available subtitles...", speak=True)

		def _worker(cancelEvent, controller):
			res = self._subDownloader.inspectSubtitles(url, cancelEvent, controller)
			wx.CallAfter(self._onInspectFinished, res)

		if not self._runner.startTask(_worker, name="MediaForgeInspectSubs"):
			self._isBusy = False
			self._syncControlStates()
			self._setStatus("Another process is already running.", speak=True, isError=True)

	def _onInspectFinished(self, res: subtitles.SubtitleInspectionResult) -> None:
		if self._isClosing or not self:
			return
		self._isBusy = False
		self._syncControlStates()

		if res.success:
			if res.title:
				self._titleText.SetValue(res.title)
			if res.languages:
				self._updateLanguageChoices(res.languages)
			self._setStatus(res.message, speak=True)
		elif res.cancelled:
			self._setStatus(res.message or "Subtitle check cancelled.", speak=True)
		else:
			self._setStatus(res.message, speak=True, isError=True)

	def _onDownload(self, evt) -> None:
		if self._isBusy:
			return
		url = self._urlText.GetValue().strip()
		langCode = self._langCombo.GetValue().strip() or "en"
		includeAuto = bool(self._autoSubsCheck.GetValue())
		outFmt = self._getSelectedFormatCode()
		outDir = self._folderText.GetValue().strip() or subtitles.getDefaultSubtitlesOutputDir()

		self._isBusy = True
		self._syncControlStates()
		self._setStatus(f"Downloading subtitles ({langCode}, {outFmt.upper()})...", speak=True)

		def _onProgress(pct: float, detail: str) -> None:
			if self._isClosing:
				return
			wx.CallAfter(self._setStatus, f"Progress: {int(pct)}% — {detail}", False, False)

		def _worker(cancelEvent, controller):
			res = self._subDownloader.downloadSubtitles(
				url=url,
				languageCode=langCode,
				includeAutoSubs=includeAuto,
				outputFormat=outFmt,
				outputDir=outDir,
				cancelEvent=cancelEvent,
				controller=controller,
				onProgress=_onProgress,
			)
			wx.CallAfter(self._onDownloadFinished, res)

		if not self._runner.startTask(_worker, name="MediaForgeDownloadSubs"):
			self._isBusy = False
			self._syncControlStates()
			self._setStatus("Another process is already running.", speak=True, isError=True)

	def _onDownloadFinished(self, res: subtitles.SubtitleDownloadResult) -> None:
		if self._isClosing or not self:
			return
		self._isBusy = False
		self._syncControlStates()

		if res.success:
			if res.outputPath:
				self._lastOutputDir = res.outputPath
			self._setStatus(res.message, speak=True)
		elif res.cancelled:
			self._setStatus(res.message or "Subtitle download cancelled.", speak=True)
		else:
			self._setStatus(res.message, speak=True, isError=True)

	def _onBrowseFolder(self, evt) -> None:
		currentDir = self._folderText.GetValue().strip() or subtitles.getDefaultSubtitlesOutputDir()
		dlg = wx.DirDialog(
			self,
			message="Select subtitles output folder",
			defaultPath=currentDir if os.path.isdir(currentDir) else downloader.getDefaultBaseDownloadDir(),
			style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST,
		)
		try:
			if dlg.ShowModal() == wx.ID_OK:
				selectedPath = dlg.GetPath()
				self._folderText.SetValue(selectedPath)
				self._lastOutputDir = selectedPath
		finally:
			dlg.Destroy()

	def _onOpenFolder(self, evt) -> None:
		typedDir = self._folderText.GetValue().strip()
		try:
			if self._lastOutputDir and os.path.isdir(self._lastOutputDir):
				targetDir = self._lastOutputDir
			elif typedDir:
				os.makedirs(typedDir, exist_ok=True)
				targetDir = typedDir
			else:
				targetDir = subtitles.getDefaultSubtitlesOutputDir()

			if os.name == "nt":
				os.startfile(targetDir)
			else:
				subprocess.Popen(["xdg-open", targetDir])
			self._notifier.announce(f"Opening folder {targetDir}.")
		except Exception:
			log.error("MediaForge: failed to open subtitles output folder", exc_info=True)
			self._setStatus("Unable to open the output folder.", speak=True, isError=True)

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
		self._runner.cleanup()
		if callable(self._onCloseCallback):
			try:
				self._onCloseCallback()
			except Exception:
				log.debugWarning("MediaForge: error in subtitles dialog onCloseCallback", exc_info=True)
		self.Destroy()

	def requestCleanup(self) -> None:
		self._isClosing = True
		self._runner.cleanup()