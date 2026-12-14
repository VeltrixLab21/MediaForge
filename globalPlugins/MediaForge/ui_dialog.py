# -*- coding: UTF-8 -*-

import os
import subprocess
from typing import Callable, Optional
import wx
from logHandler import log

from . import config_manager
from . import downloader
from . import notifier
from . import process_manager


class DownloaderDialog(wx.Dialog):
	"""Dialog for downloading MP4 video or MP3 audio from multiple sources and playlists."""

	_VIDEO_QUALITIES = [
		("Best (Auto)", "best"),
		("1080p (Full HD)", "1080p"),
		("720p (HD)", "720p"),
		("480p (SD)", "480p"),
	]
	_AUDIO_QUALITIES = [
		("Best (320 kbps)", "320k"),
		("High (192 kbps)", "192k"),
		("Standard (128 kbps)", "128k"),
	]

	def __init__(
		self,
		parent: Optional[wx.Window],
		statusNotifier: Optional[notifier.StatusNotifier] = None,
		onCloseCallback: Optional[Callable[[], None]] = None,
	):
		super().__init__(
			parent,
			title="Download Video / Audio & Playlist",
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
		)
		self._notifier = statusNotifier or notifier.StatusNotifier()
		self._onCloseCallback = onCloseCallback
		self._downloader = downloader.YouTubeDownloader()
		self._runner = process_manager.BackgroundTaskRunner()
		self._isBusy = False
		self._isClosing = False
		self._lastOutputDir: str = ""

		self._buildControls()
		self._layoutControls()
		self._bindEvents()
		self._loadInitialValues()
		self._syncControlStates()

		self.SetMinSize((540, 495))
		self.Fit()
		self.CentreOnParent()

	def _buildControls(self) -> None:
		panel = self

		self._urlLabel = wx.StaticText(panel, label="&Media or Playlist URL:")
		self._urlText = wx.TextCtrl(
			panel,
			name="Media or Playlist URL",
			style=wx.TE_PROCESS_ENTER,
		)

		self._checkBtn = wx.Button(panel, label="&Inspect Media")

		self._playlistCheck = wx.CheckBox(
			panel,
			label="Download as &Playlist (all items in list)",
			name="Download as Playlist",
		)

		self._titleLabel = wx.StaticText(panel, label="&Title:")
		self._titleText = wx.TextCtrl(
			panel,
			value="Not checked",
			name="Media or Playlist Title",
			style=wx.TE_READONLY,
		)

		self._durationLabel = wx.StaticText(panel, label="&Duration / Item Count:")
		self._durationText = wx.TextCtrl(
			panel,
			value="-",
			name="Duration or Item Count",
			style=wx.TE_READONLY,
		)

		self._uploaderLabel = wx.StaticText(panel, label="&Channel / Uploader:")
		self._uploaderText = wx.TextCtrl(
			panel,
			value="-",
			name="Channel or Uploader",
			style=wx.TE_READONLY,
		)

		self._formatLabel = wx.StaticText(panel, label="&Download Format:")
		self._formatChoice = wx.Choice(
			panel,
			choices=["MP4 (Video)", "MP3 (Audio)"],
			name="Download Format",
		)

		self._qualityLabel = wx.StaticText(panel, label="Download &Quality:")
		self._qualityChoice = wx.Choice(
			panel,
			choices=[],
			name="Download Quality",
		)

		self._folderLabel = wx.StaticText(panel, label="Output &Folder:")
		self._folderText = wx.TextCtrl(
			panel,
			name="Output Folder",
		)
		self._browseBtn = wx.Button(panel, label="B&rowse...")

		self._downloadBtn = wx.Button(panel, label="&Start Download")
		self._cancelBtn = wx.Button(panel, label="&Cancel Download")
		self._openFolderBtn = wx.Button(panel, label="&Open Output Folder")

		self._statusLabel = wx.StaticText(panel, label="&Process Status:")
		self._statusText = wx.TextCtrl(
			panel,
			value="Ready. Enter a media link and press Inspect Media or Start Download.",
			name="Process Status",
			style=wx.TE_READONLY | wx.TE_MULTILINE,
		)

		self._closeBtn = wx.Button(panel, id=wx.ID_CANCEL, label="&Close")

	def _layoutControls(self) -> None:
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		pad = 8

		urlRow = wx.BoxSizer(wx.HORIZONTAL)
		urlRow.Add(self._urlText, proportion=1, flag=wx.EXPAND | wx.RIGHT, border=pad)
		urlRow.Add(self._checkBtn, proportion=0)

		mainSizer.Add(self._urlLabel, flag=wx.LEFT | wx.RIGHT | wx.TOP, border=pad)
		mainSizer.Add(urlRow, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)
		mainSizer.Add(self._playlistCheck, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		metaGrid = wx.FlexGridSizer(rows=3, cols=2, vgap=6, hgap=10)
		metaGrid.AddGrowableCol(1, proportion=1)
		metaGrid.Add(self._titleLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		metaGrid.Add(self._titleText, flag=wx.EXPAND)
		metaGrid.Add(self._durationLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		metaGrid.Add(self._durationText, flag=wx.EXPAND)
		metaGrid.Add(self._uploaderLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		metaGrid.Add(self._uploaderText, flag=wx.EXPAND)
		mainSizer.Add(metaGrid, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		optGrid = wx.FlexGridSizer(rows=3, cols=2, vgap=6, hgap=10)
		optGrid.AddGrowableCol(1, proportion=1)
		optGrid.Add(self._formatLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		optGrid.Add(self._formatChoice, flag=wx.EXPAND)
		optGrid.Add(self._qualityLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		optGrid.Add(self._qualityChoice, flag=wx.EXPAND)

		folderRow = wx.BoxSizer(wx.HORIZONTAL)
		folderRow.Add(self._folderText, proportion=1, flag=wx.EXPAND | wx.RIGHT, border=pad)
		folderRow.Add(self._browseBtn, proportion=0)

		optGrid.Add(self._folderLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		optGrid.Add(folderRow, flag=wx.EXPAND)
		mainSizer.Add(optGrid, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		actionRow = wx.BoxSizer(wx.HORIZONTAL)
		actionRow.Add(self._downloadBtn, flag=wx.RIGHT, border=pad)
		actionRow.Add(self._cancelBtn, flag=wx.RIGHT, border=pad)
		actionRow.Add(self._openFolderBtn, flag=wx.RIGHT, border=pad)
		mainSizer.Add(actionRow, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		mainSizer.Add(self._statusLabel, flag=wx.LEFT | wx.RIGHT, border=pad)
		mainSizer.Add(
			self._statusText,
			proportion=1,
			flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM,
			border=pad,
		)

		bottomRow = wx.BoxSizer(wx.HORIZONTAL)
		bottomRow.AddStretchSpacer()
		bottomRow.Add(self._closeBtn, flag=wx.ALL, border=pad)
		mainSizer.Add(bottomRow, flag=wx.EXPAND)

		self.SetSizer(mainSizer)

	def _bindEvents(self) -> None:
		self._urlText.Bind(wx.EVT_TEXT, self._onUrlChanged)
		self._urlText.Bind(wx.EVT_TEXT_ENTER, self._onCheckVideo)
		self._checkBtn.Bind(wx.EVT_BUTTON, self._onCheckVideo)
		self._playlistCheck.Bind(wx.EVT_CHECKBOX, self._onPlaylistToggled)
		self._formatChoice.Bind(wx.EVT_CHOICE, self._onFormatChanged)
		self._browseBtn.Bind(wx.EVT_BUTTON, self._onBrowseFolder)
		self._downloadBtn.Bind(wx.EVT_BUTTON, self._onStartDownload)
		self._cancelBtn.Bind(wx.EVT_BUTTON, self._onCancelDownload)
		self._openFolderBtn.Bind(wx.EVT_BUTTON, self._onOpenResultFolder)
		self._closeBtn.Bind(wx.EVT_BUTTON, self._onCloseButton)
		self.Bind(wx.EVT_CLOSE, self._onWindowClose)

	def _refreshQualityChoices(self, fmt: str) -> None:
		items = self._AUDIO_QUALITIES if fmt == "mp3" else self._VIDEO_QUALITIES
		self._qualityChoice.Set([label for label, _ in items])
		self._qualityChoice.SetSelection(0)

	def _getSelectedQualityCode(self) -> str:
		fmt = self._getSelectedFormat()
		items = self._AUDIO_QUALITIES if fmt == "mp3" else self._VIDEO_QUALITIES
		idx = self._qualityChoice.GetSelection()
		if 0 <= idx < len(items):
			return items[idx][1]
		return items[0][1]

	def _loadInitialValues(self) -> None:
		defaultFmt = config_manager.getDefaultFormat()
		self._formatChoice.SetSelection(1 if defaultFmt == "mp3" else 0)
		self._refreshQualityChoices(self._getSelectedFormat())

		savedDir = (config_manager.getDownloadDir() or "").strip()
		defaultBase = downloader.getDefaultBaseDownloadDir()
		baseDir = savedDir or defaultBase
		try:
			downloader.ensureDefaultDownloadFolders(baseDir)
		except OSError:
			log.debugWarning("MediaForge: failed to prepare default subfolders", exc_info=True)
		self._folderText.SetValue(baseDir)

	def _getSelectedFormat(self) -> str:
		return "mp3" if self._formatChoice.GetSelection() == 1 else "mp4"

	def _isPlaylistMode(self) -> bool:
		return bool(self._playlistCheck.GetValue())

	def _resetMetadataFields(self) -> None:
		if self._titleText.GetValue() != "Not checked":
			self._titleText.SetValue("Not checked")
			self._durationText.SetValue("-")
			self._uploaderText.SetValue("-")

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
			log.debugWarning("MediaForge: failed to update dialog status", exc_info=True)

	def _syncControlStates(self) -> None:
		idle = not self._isBusy
		self._urlText.Enable(idle)
		self._checkBtn.Enable(idle)
		self._playlistCheck.Enable(idle)
		self._formatChoice.Enable(idle)
		self._qualityChoice.Enable(idle)
		self._folderText.Enable(idle)
		self._browseBtn.Enable(idle)
		self._downloadBtn.Enable(idle)
		self._cancelBtn.Enable(self._isBusy)
		self._openFolderBtn.Enable(idle)
		self._closeBtn.Enable(idle)

	def _onUrlChanged(self, evt) -> None:
		if self._isBusy:
			return
		self._resetMetadataFields()

	def _onPlaylistToggled(self, evt) -> None:
		if self._isBusy:
			return
		self._resetMetadataFields()

	def _onFormatChanged(self, evt) -> None:
		fmt = self._getSelectedFormat()
		config_manager.setDefaultFormat(fmt)
		self._refreshQualityChoices(fmt)

	def _onBrowseFolder(self, evt) -> None:
		currentDir = self._folderText.GetValue().strip() or config_manager.getDownloadDir()
		if not os.path.isdir(currentDir):
			currentDir = downloader.getDefaultBaseDownloadDir()

		dlg = wx.DirDialog(
			self,
			message="Select download output folder",
			defaultPath=currentDir,
			style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST,
		)
		try:
			if dlg.ShowModal() == wx.ID_OK:
				selectedPath = dlg.GetPath()
				try:
					downloader.ensureDefaultDownloadFolders(selectedPath)
				except OSError:
					log.debugWarning("MediaForge: failed to create subfolders in selected directory", exc_info=True)
				self._folderText.SetValue(selectedPath)
				config_manager.setDownloadDir(selectedPath)
				self._setStatus(f"Output folder set to {selectedPath}.", speak=True)
		finally:
			dlg.Destroy()

	def _onOpenResultFolder(self, evt) -> None:
		baseDir = self._folderText.GetValue().strip() or downloader.getDefaultBaseDownloadDir()
		fmt = self._getSelectedFormat()
		try:
			if self._lastOutputDir and os.path.isdir(self._lastOutputDir):
				targetDir = self._lastOutputDir
			else:
				targetDir = downloader.resolveFormatOutputDir(baseDir, fmt)
			if os.name == "nt":
				os.startfile(targetDir)
			else:
				subprocess.Popen(["xdg-open", targetDir])
			self._notifier.announce(f"Opening folder {targetDir}.")
		except Exception:
			log.error("MediaForge: failed to open output folder", exc_info=True)
			self._setStatus("Unable to open the output folder.", speak=True, isError=True)

	def _onCheckVideo(self, evt) -> None:
		if self._isBusy:
			return

		url = self._urlText.GetValue().strip()
		isPlaylist = self._isPlaylistMode()
		self._isBusy = True
		self._syncControlStates()
		statusMsg = "Checking playlist information..." if isPlaylist else "Checking media information..."
		self._setStatus(statusMsg, speak=True)

		def _worker(cancelEvent, controller):
			result = self._downloader.fetchMetadata(
				url,
				cancelEvent,
				controller,
				isPlaylist=isPlaylist,
			)
			wx.CallAfter(self._onMetadataFinished, result)

		if not self._runner.startTask(_worker, name="MediaForgeMetadata"):
			self._isBusy = False
			self._syncControlStates()
			self._setStatus("Another process is already running.", speak=True, isError=True)

	def _onMetadataFinished(self, result: downloader.DownloadResult) -> None:
		if self._isClosing or not self:
			return

		self._isBusy = False
		self._syncControlStates()

		if result.success and result.metadata:
			meta = result.metadata
			self._titleText.SetValue(meta.title)
			self._durationText.SetValue(meta.durationText)
			self._uploaderText.SetValue(meta.uploader)
			self._setStatus(result.message, speak=True)
		elif result.cancelled:
			self._setStatus(result.message or "Media check cancelled.", speak=True)
		else:
			self._setStatus(result.message, speak=True, isError=True)

	def _onStartDownload(self, evt) -> None:
		if self._isBusy:
			return

		url = self._urlText.GetValue().strip()
		fmt = self._getSelectedFormat()
		qualityCode = self._getSelectedQualityCode()
		isPlaylist = self._isPlaylistMode()
		outputDir = self._folderText.GetValue().strip() or downloader.getDefaultBaseDownloadDir()

		config_manager.setDefaultFormat(fmt)
		if outputDir:
			config_manager.setDownloadDir(outputDir)

		self._isBusy = True
		self._syncControlStates()
		self._notifier.resetProgressState()
		targetLabel = f"playlist ({fmt.upper()})" if isPlaylist else f"{fmt.upper()} format"
		self._setStatus(f"Starting {targetLabel} download...", speak=True)

		def _onProgress(pct: float, detail: str) -> None:
			if self._isClosing:
				return
			wx.CallAfter(self._handleProgressUpdate, pct, detail)

		def _worker(cancelEvent, controller):
			result = self._downloader.downloadMedia(
				url=url,
				fmt=fmt,
				outputDir=outputDir,
				cancelEvent=cancelEvent,
				controller=controller,
				onProgress=_onProgress,
				quality=qualityCode,
				isPlaylist=isPlaylist,
			)
			wx.CallAfter(self._onDownloadFinished, result)

		if not self._runner.startTask(_worker, name="MediaForgeDownload"):
			self._isBusy = False
			self._syncControlStates()
			self._setStatus("Another process is already running.", speak=True, isError=True)

	def _handleProgressUpdate(self, pct: float, detail: str) -> None:
		if self._isClosing or not self:
			return
		clamped = max(0, min(100, int(pct)))
		msg = f"Downloading: {clamped}% ({detail})" if detail else f"Downloading: {clamped}%"
		self._setStatus(msg, speak=False)
		self._notifier.announceProgress(pct, detail)

	def _onDownloadFinished(self, result: downloader.DownloadResult) -> None:
		if self._isClosing or not self:
			return

		self._isBusy = False
		self._syncControlStates()

		if result.success:
			if result.outputPath:
				self._lastOutputDir = result.outputPath
			config_manager.saveConfig()
			self._setStatus(result.message, speak=True)
		elif result.cancelled:
			self._setStatus(result.message or "Download cancelled.", speak=True)
		else:
			self._setStatus(result.message, speak=True, isError=True)

	def _onCancelDownload(self, evt) -> None:
		if not self._isBusy:
			return
		self._setStatus("Cancelling process...", speak=True)
		self._runner.cancelCurrent()

	def _onCloseButton(self, evt) -> None:
		if self._isBusy:
			self._setStatus(
				"A process is currently running. Press Cancel Download first or wait until it finishes.",
				speak=True,
				isError=True,
			)
			return
		self.Close()

	def _onWindowClose(self, evt) -> None:
		if self._isBusy:
			if evt.CanVeto():
				evt.Veto()
			self._setStatus(
				"A process is currently running. Cancel the download before closing the dialog.",
				speak=True,
				isError=True,
			)
			return

		self._isClosing = True
		self._runner.cleanup()
		if callable(self._onCloseCallback):
			try:
				self._onCloseCallback()
			except Exception:
				log.debugWarning("MediaForge: error in onCloseCallback", exc_info=True)
		self.Destroy()

	def requestCleanup(self) -> None:
		self._isClosing = True
		self._runner.cleanup()